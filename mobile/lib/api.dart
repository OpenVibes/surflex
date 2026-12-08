// Talks to a Surflex server. The session token is kept in the platform keystore; pictures and video
// use the short-lived signed path (/m/<token>/…) the server hands out, like the web app.

import 'dart:async';
import 'dart:convert';
import 'dart:io' show Platform;

import 'package:flutter/foundation.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:http/http.dart' as http;
import 'package:shared_preferences/shared_preferences.dart';

typedef Json = Map<String, dynamic>;

class ApiError implements Exception {
  ApiError(this.status, this.message, [this.code]);
  final int status;
  final String message;
  final String? code;
  @override
  String toString() => message;
}

class Api extends ChangeNotifier {
  Api._();
  static final Api i = Api._();

  static const _store = FlutterSecureStorage();
  final _client = http.Client();

  String server = '';
  String? _token;
  Json? me;
  String? _mediaBase;
  double _mediaExpires = 0;

  bool get signedIn => _token != null && me != null;
  bool get isAdmin => me?['role'] == 'owner' || me?['role'] == 'admin';

  Future<void> load() async {
    final prefs = await SharedPreferences.getInstance();
    server = prefs.getString('server') ?? '';
    _token = await _store.read(key: 'token');
    if (server.isNotEmpty && _token != null) {
      try {
        me = await get('/me');
        await mediaBase();
      } on ApiError catch (e) {
        if (e.status == 401) await _forget();
        // other failures (server off, no network): stay signed in and let the screens retry
        if (e.status != 401) me = {'name': '', 'role': 'member'};
      }
    }
  }

  /// "100.64.0.1:8830", "surflex.example.com" or a full URL become a base URL without a trailing slash.
  static String normalise(String raw) {
    var s = raw.trim();
    if (s.isEmpty) return s;
    if (!s.contains('://')) s = 'http://$s';
    final u = Uri.tryParse(s);
    if (u == null || u.host.isEmpty) return '';
    var out =
        '${u.scheme}://${u.host}${u.hasPort ? ':${u.port}' : (u.scheme == 'http' && !RegExp(r'[a-z]').hasMatch(u.host.split('.').last) ? ':8830' : '')}';
    final path = u.path.replaceAll(RegExp(r'/+$'), '');
    if (path.isNotEmpty && path != '/app') out += path;
    return out;
  }

  Future<Json> probe(String base) async {
    final r = await _send('GET', '$base/api/v1/health', auth: false).timeout(const Duration(seconds: 8));
    final health = _decode(r);
    if (health is! Map || health['app'] != 'surflex') {
      throw ApiError(0, "That address answers, but it isn't a Surflex server.");
    }
    final state = _decode(await _send('GET', '$base/api/v1/auth/state', auth: false));
    return {...Map<String, dynamic>.from(health), ...Map<String, dynamic>.from(state as Map)};
  }

  Future<void> signIn(String base, String email, String password, {String? code}) async {
    final r = await _send(
      'POST',
      '$base/api/v1/auth/login',
      auth: false,
      body: {
        'email': email,
        'password': password,
        if (code != null && code.isNotEmpty) 'code': code,
        'device': deviceName,
      },
    );
    final data = _check(r) as Map;
    server = base;
    _token = data['token'] as String;
    me = Map<String, dynamic>.from(data['user'] as Map);
    _mediaBase = null;
    await _store.write(key: 'token', value: _token);
    final prefs = await SharedPreferences.getInstance();
    await prefs.setString('server', base);
    await mediaBase();
    notifyListeners();
  }

  Future<void> signOut() async {
    try {
      await post('/auth/logout');
    } catch (_) {}
    await _forget();
    notifyListeners();
  }

  Future<void> _forget() async {
    _token = null;
    me = null;
    _mediaBase = null;
    await _store.delete(key: 'token');
  }

  static String get deviceName {
    if (kIsWeb) return 'Surflex web';
    if (Platform.isAndroid) return 'Surflex for Android';
    if (Platform.isIOS) return 'Surflex for iPhone';
    return 'Surflex app';
  }

  // ------------------------------------------------------------------ requests

  Future<dynamic> get(String path) async => _check(await _send('GET', '$server/api/v1$path'));
  Future<dynamic> post(String path, [Object? body]) async =>
      _check(await _send('POST', '$server/api/v1$path', body: body));
  Future<dynamic> put(String path, [Object? body]) async =>
      _check(await _send('PUT', '$server/api/v1$path', body: body));
  Future<dynamic> delete(String path) async => _check(await _send('DELETE', '$server/api/v1$path'));

  Future<http.Response> _send(String method, String url, {Object? body, bool auth = true}) async {
    final req = http.Request(method, Uri.parse(url));
    req.headers['Accept'] = 'application/json';
    req.headers['User-Agent'] = 'SurflexMobile/1.0 ($deviceName)';
    if (auth && _token != null) req.headers['Authorization'] = 'Bearer $_token';
    if (body != null) {
      req.headers['Content-Type'] = 'application/json';
      req.body = jsonEncode(body);
    }
    try {
      final streamed = await _client.send(req).timeout(const Duration(seconds: 20));
      return await http.Response.fromStream(streamed);
    } on TimeoutException {
      throw ApiError(0, "The server didn't answer in time. Is it on, and is Tailscale connected?");
    } catch (_) {
      throw ApiError(0, "Can't reach the server. Check the address and your connection.");
    }
  }

  dynamic _decode(http.Response r) {
    final type = r.headers['content-type'] ?? '';
    final text = utf8.decode(r.bodyBytes);
    if (type.contains('json')) return jsonDecode(text);
    return text;
  }

  dynamic _check(http.Response r) {
    final data = _decode(r);
    if (r.statusCode >= 200 && r.statusCode < 300) return data;
    final msg = data is Map
        ? (data['message'] ?? 'Request failed (${r.statusCode})')
        : 'Request failed (${r.statusCode})';
    final code = data is Map ? data['error'] as String? : null;
    if (r.statusCode == 401 && _token != null && code != 'totp_required') {
      _forget().then((_) => notifyListeners());
    }
    throw ApiError(r.statusCode, msg.toString(), code);
  }

  // ------------------------------------------------------------------ media

  /// The signed prefix for pictures; refreshed an hour before it runs out.
  Future<String> mediaBase() async {
    final now = DateTime.now().millisecondsSinceEpoch / 1000;
    if (_mediaBase == null || _mediaExpires - now < 3600) {
      final m = await get('/media-token') as Map;
      _mediaBase = m['base'] as String;
      _mediaExpires = (m['expires'] as num).toDouble();
    }
    return _mediaBase!;
  }

  /// Full URL for a catalogue picture path such as `items/<id>/art/still-card.jpg?v=3`.
  String? pic(String? path) {
    if (path == null || path.isEmpty || _mediaBase == null) return null;
    return '$server$_mediaBase$path';
  }

  /// A path the server already signed (from /play) made absolute.
  String abs(String path) => path.startsWith('http') ? path : '$server$path';
}
