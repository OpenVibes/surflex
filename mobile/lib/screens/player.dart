// The player: HLS through the platform's own player (ExoPlayer on Android, AVPlayer on iOS, both decode
// HEVC in hardware), audio track, subtitle and quality menus, resume, double-tap to skip, progress saving
// and the next episode.

import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:http/http.dart' as http;
import 'package:shared_preferences/shared_preferences.dart';
import 'package:video_player/video_player.dart';
import 'package:wakelock_plus/wakelock_plus.dart';

import '../api.dart';
import '../ui.dart';

class PlayerScreen extends StatefulWidget {
  const PlayerScreen({super.key, required this.id, this.startAt});
  final String id;
  final double? startAt;

  @override
  State<PlayerScreen> createState() => _PlayerScreenState();
}

class _PlayerScreenState extends State<PlayerScreen> {
  Json? _p;
  VideoPlayerController? _v;
  String? _error;
  bool _controls = true;
  Timer? _hide;
  Timer? _save;
  bool _started = false;
  int _sub = -1;
  String _subText = '';
  List<VideoAudioTrack> _audio = [];
  List<VideoTrack> _qualities = [];
  String? _quality; // null = auto
  bool _scrubbing = false;
  double _scrubTo = 0;
  int? _countdown;
  Timer? _countdownTimer;
  String? _flash; // "+10" / "-10" feedback after a double tap
  bool _triedFallback = false;
  Timer? _flashTimer;

  @override
  void initState() {
    super.initState();
    SystemChrome.setPreferredOrientations([DeviceOrientation.landscapeLeft, DeviceOrientation.landscapeRight]);
    SystemChrome.setEnabledSystemUIMode(SystemUiMode.immersiveSticky);
    WakelockPlus.enable();
    _open();
  }

  @override
  void dispose() {
    _hide?.cancel();
    _save?.cancel();
    _countdownTimer?.cancel();
    _flashTimer?.cancel();
    _saveProgress();
    _v?.removeListener(_tick);
    _v?.dispose();
    WakelockPlus.disable();
    SystemChrome.setPreferredOrientations([DeviceOrientation.portraitUp]);
    SystemChrome.setEnabledSystemUIMode(SystemUiMode.edgeToEdge);
    super.dispose();
  }

  Future<void> _open() async {
    try {
      final p = Map<String, dynamic>.from(await Api.i.get('/items/${widget.id}/play') as Map);
      setState(() => _p = p);
      final start = widget.startAt ?? (p['resume'] as num?)?.toDouble() ?? 0;
      await _start(Api.i.abs(p['hls'] as String), start);
    } on ApiError catch (e) {
      setState(() => _error = e.message);
    } catch (e) {
      // Phones without an HEVC (10-bit) decoder fail here; the server's H.264 versions play anywhere.
      final fallback = _h264Fallback();
      if (fallback != null) {
        try {
          final start = widget.startAt ?? (_p!['resume'] as num?)?.toDouble() ?? 0;
          await _start(fallback, start);
          if (mounted) toast(context, "This phone can't decode HEVC, so you're watching the H.264 version.");
          return;
        } catch (_) {}
      }
      setState(
        () => _error = _h264Fallback() == null && '${_p?['codec']}'.contains(RegExp('hev|hvc'))
            ? "This video is HEVC (H.265) and this phone can't decode it. Ask an admin to turn on the low-speed "
                  'versions (SURFLEX_LADDER) or set SURFLEX_HEVC=h264.'
            : "This video won't play on this device (${e.toString().split('\n').first}).",
      );
    }
  }

  /// The best H.264 version's single-version playlist, when the original is HEVC.
  String? _h264Fallback() {
    final p = _p;
    if (p == null || _triedFallback) return null;
    if (!'${p['codec']}'.contains(RegExp('hev|hvc'))) return null;
    final vs = ((p['versions'] as List?) ?? const []).cast<Map>().map((v) => v['height'] as int).toList()..sort();
    if (vs.isEmpty) return null;
    _triedFallback = true;
    return '${Api.i.abs(p['hls'] as String)}?v=q${vs.last}';
  }

  Future<void> _start(String url, double start) async {
    final old = _v;
    old?.removeListener(_tick);
    final v = VideoPlayerController.networkUrl(
      Uri.parse(url),
      formatHint: VideoFormat.hls,
      videoPlayerOptions: VideoPlayerOptions(allowBackgroundPlayback: false),
    );
    setState(() => _v = v);
    await old?.dispose();
    await v.initialize();
    if (start > 5) await v.seekTo(Duration(milliseconds: (start * 1000).round()));
    v.addListener(_tick);
    await v.play();
    _scheduleHide();
    _save ??= Timer.periodic(const Duration(seconds: 10), (_) => _saveProgress());
    _setupTracks();
  }

  Future<void> _setupTracks() async {
    final v = _v!;
    final prefs = await SharedPreferences.getInstance();
    try {
      if (v.isAudioTrackSupportAvailable()) {
        _audio = await v.getAudioTracks();
        final want = prefs.getString('audio');
        if (want != null && _audio.length > 1) {
          final match = _audio.where((t) => (t.label ?? t.language ?? '').split(' ').first == want).firstOrNull;
          if (match != null && !match.isSelected) await v.selectAudioTrack(match.id);
          _audio = await v.getAudioTracks();
        }
      }
    } catch (_) {}
    try {
      if (v.isVideoTrackSupportAvailable()) {
        final tracks = await v.getVideoTracks();
        final byHeight = <int, VideoTrack>{};
        for (final t in tracks) {
          final h = t.height ?? 0;
          if (h > 0 && (byHeight[h] == null || (t.bitrate ?? 0) > (byHeight[h]!.bitrate ?? 0))) byHeight[h] = t;
        }
        _qualities = byHeight.values.toList()..sort((a, b) => (b.height ?? 0).compareTo(a.height ?? 0));
      }
    } catch (_) {}
    final subs = (_p!['subs'] as List?) ?? const [];
    final wantSub = prefs.getString('subs');
    final forced = subs.indexWhere((s) => (s as Map)['forced'] == true);
    final i = wantSub == null || wantSub.isEmpty ? forced : subs.indexWhere((s) => (s as Map)['label'] == wantSub);
    if (i >= 0) await _setSub(i, remember: false);
    if (mounted) setState(() {});
  }

  void _tick() {
    final v = _v;
    if (v == null || !mounted) return;
    final value = v.value;
    final cap = value.caption.text;
    if (cap != _subText) _subText = cap;
    final next = _p?['next'];
    if (value.isCompleted && next != null && _countdown == null) _startCountdown();
    if (value.hasError && _error == null) {
      final fallback = _h264Fallback();
      if (fallback != null) {
        final at = value.position.inMilliseconds / 1000;
        _start(fallback, at)
            .then((_) {
              if (mounted) toast(context, "This phone can't decode HEVC, so you're watching the H.264 version.");
            })
            .catchError((Object e) {
              if (mounted) setState(() => _error = 'Playback failed.');
            });
        return;
      }
      _error = value.errorDescription ?? 'Playback failed.';
    }
    setState(() {});
  }

  void _saveProgress() {
    final v = _v;
    if (v == null || !v.value.isInitialized) return;
    final pos = v.value.position.inMilliseconds / 1000;
    if (pos < 1) return;
    final dur = v.value.duration.inMilliseconds / 1000;
    Api.i
        .post('/items/${widget.id}/progress', {'position': pos, if (dur > 0) 'duration': dur, 'started': !_started})
        .catchError((_) => null);
    _started = true;
  }

  void _scheduleHide() {
    _hide?.cancel();
    _hide = Timer(const Duration(milliseconds: 3500), () {
      if (mounted && (_v?.value.isPlaying ?? false) && !_scrubbing) setState(() => _controls = false);
    });
  }

  void _toggleControls() {
    setState(() => _controls = !_controls);
    if (_controls) _scheduleHide();
  }

  void _seekBy(int seconds) {
    final v = _v;
    if (v == null) return;
    final to = v.value.position + Duration(seconds: seconds);
    v.seekTo(to < Duration.zero ? Duration.zero : to);
    _flashTimer?.cancel();
    setState(() => _flash = seconds > 0 ? '+$seconds' : '$seconds');
    _flashTimer = Timer(const Duration(milliseconds: 650), () => mounted ? setState(() => _flash = null) : null);
    if (_controls) _scheduleHide();
  }

  void _playPause() {
    final v = _v;
    if (v == null) return;
    if (v.value.isPlaying) {
      v.pause();
      _hide?.cancel();
      setState(() => _controls = true);
    } else {
      if (v.value.isCompleted) v.seekTo(Duration.zero);
      v.play();
      _scheduleHide();
    }
  }

  Future<void> _setSub(int i, {bool remember = true}) async {
    final subs = (_p!['subs'] as List?) ?? const [];
    _sub = i;
    if (remember) {
      final prefs = await SharedPreferences.getInstance();
      await prefs.setString('subs', i >= 0 ? '${(subs[i] as Map)['label']}' : '');
    }
    if (i < 0) {
      await _v?.setClosedCaptionFile(null);
    } else {
      final url = Api.i.abs('${(subs[i] as Map)['url']}');
      await _v?.setClosedCaptionFile(http.get(Uri.parse(url)).then((r) => WebVTTCaptionFile(r.body)));
    }
    if (mounted) setState(() {});
  }

  Future<void> _setAudio(VideoAudioTrack t) async {
    await _v?.selectAudioTrack(t.id);
    final prefs = await SharedPreferences.getInstance();
    await prefs.setString('audio', (t.label ?? t.language ?? '').split(' ').first);
    _audio = await _v!.getAudioTracks();
    if (mounted) setState(() {});
  }

  Future<void> _setQuality(VideoTrack? t) async {
    await _v?.selectVideoTrack(t);
    setState(() => _quality = t?.id);
  }

  void _startCountdown() {
    _countdown = 10;
    _countdownTimer = Timer.periodic(const Duration(seconds: 1), (t) {
      if (!mounted) return t.cancel();
      setState(() => _countdown = _countdown! - 1);
      if (_countdown! <= 0) {
        t.cancel();
        _playNext();
      }
    });
  }

  void _playNext() {
    final next = _p?['next'] as Map?;
    if (next == null) return;
    _countdownTimer?.cancel();
    Navigator.of(context).pushReplacement(
      PageRouteBuilder(
        pageBuilder: (_, _, _) => PlayerScreen(id: next['id'] as String),
        transitionsBuilder: (_, a, _, c) => FadeTransition(opacity: a, child: c),
      ),
    );
  }

  // ------------------------------------------------------------------ menus

  Future<void> _menu(String title, List<(String, bool, VoidCallback)> options, {String? empty}) async {
    _hide?.cancel();
    await showModalBottomSheet<void>(
      context: context,
      backgroundColor: C.panel,
      isScrollControlled: true,
      constraints: const BoxConstraints(maxWidth: 520),
      shape: const RoundedRectangleBorder(borderRadius: BorderRadius.vertical(top: Radius.circular(10))),
      builder: (c) => SafeArea(
        child: ConstrainedBox(
          constraints: BoxConstraints(maxHeight: MediaQuery.sizeOf(c).height * .8),
          child: ListView(
            shrinkWrap: true,
            padding: const EdgeInsets.symmetric(vertical: 10),
            children: [
              Padding(
                padding: const EdgeInsets.fromLTRB(20, 4, 20, 8),
                child: Text(title, style: Theme.of(c).textTheme.titleMedium),
              ),
              if (options.isEmpty && empty != null)
                Padding(
                  padding: const EdgeInsets.fromLTRB(20, 0, 20, 12),
                  child: Text(empty, style: const TextStyle(color: C.muted)),
                ),
              for (final (label, on, act) in options)
                ListTile(
                  dense: true,
                  leading: Icon(Icons.check_rounded, color: on ? C.red : Colors.transparent),
                  title: Text(label, style: TextStyle(fontWeight: on ? FontWeight.w700 : FontWeight.w500)),
                  onTap: () {
                    Navigator.pop(c);
                    act();
                  },
                ),
            ],
          ),
        ),
      ),
    );
    _scheduleHide();
  }

  void _subsMenu() {
    final subs = ((_p?['subs'] as List?) ?? const []).cast<Map>();
    _menu('Subtitles', [
      if (subs.isNotEmpty) ('Off', _sub < 0, () => _setSub(-1)),
      for (final (i, s) in subs.indexed)
        (
          '${s['label']}${s['forced'] == true ? ' (forced)' : ''}${s['sdh'] == true ? ' (SDH)' : ''}',
          i == _sub,
          () => _setSub(i),
        ),
    ], empty: 'None yet. Surflex writes subtitles with speech recognition when a file has none.');
  }

  void _audioMenu() {
    _menu('Audio', [
      for (final (i, t) in _audio.indexed)
        (t.label ?? t.language ?? 'Track ${i + 1}', t.isSelected, () => _setAudio(t)),
    ], empty: 'This one has a single audio track.');
  }

  void _qualityMenu() {
    _menu('Quality', [
      ('Auto', _quality == null, () => _setQuality(null)),
      for (final (i, t) in _qualities.indexed)
        (
          '${t.height}p${i == 0 && (_p?['versions'] as List? ?? const []).isNotEmpty ? ' (original)' : ''}',
          _quality == t.id,
          () => _setQuality(t),
        ),
    ]);
  }

  // ------------------------------------------------------------------ UI

  @override
  Widget build(BuildContext context) {
    final v = _v;
    final ready = v != null && v.value.isInitialized;
    final p = _p;
    final title = p == null
        ? ''
        : p['kind'] == 'episode' && p['series'] != null
        ? '${p['series']} · S${p['season'] ?? 1} E${p['episode'] ?? '?'}  ${p['title'] ?? ''}'
        : '${p['title'] ?? ''}';

    return Scaffold(
      backgroundColor: Colors.black,
      body: _error != null
          ? _Failed(message: _error!)
          : Stack(
              fit: StackFit.expand,
              children: [
                // picture
                if (ready)
                  Center(
                    child: AspectRatio(aspectRatio: v.value.aspectRatio, child: VideoPlayer(v)),
                  )
                else if (p != null && p['backdrop'] != null)
                  Opacity(opacity: .35, child: Art(p['backdrop'] as String?)),
                // gestures: tap shows the controls, double tap on either side skips 10 s
                Row(
                  children: [
                    Expanded(
                      child: GestureDetector(
                        behavior: HitTestBehavior.translucent,
                        onTap: _toggleControls,
                        onDoubleTap: () => _seekBy(-10),
                      ),
                    ),
                    Expanded(
                      child: GestureDetector(
                        behavior: HitTestBehavior.translucent,
                        onTap: _toggleControls,
                        onDoubleTap: () => _seekBy(10),
                      ),
                    ),
                  ],
                ),
                if (_flash != null)
                  Align(
                    alignment: _flash!.startsWith('+') ? const Alignment(.6, 0) : const Alignment(-.6, 0),
                    child: Container(
                      padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 10),
                      decoration: BoxDecoration(color: Colors.black54, borderRadius: BorderRadius.circular(30)),
                      child: Text('${_flash!} s', style: const TextStyle(fontWeight: FontWeight.w800, fontSize: 18)),
                    ),
                  ),
                if (!ready || (v.value.isBuffering && !v.value.isPlaying))
                  const Center(
                    child: SizedBox(
                      width: 44,
                      height: 44,
                      child: CircularProgressIndicator(strokeWidth: 3, color: C.red),
                    ),
                  ),
                // controls
                IgnorePointer(
                  ignoring: !_controls,
                  child: AnimatedOpacity(
                    opacity: _controls ? 1 : 0,
                    duration: const Duration(milliseconds: 220),
                    child: _controlsLayer(title, ready),
                  ),
                ),
                // subtitles
                if (_sub >= 0 && _subText.isNotEmpty)
                  Positioned.fill(
                    child: IgnorePointer(
                      child: Stack(
                        children: [
                          Positioned(
                            left: 40,
                            right: 40,
                            bottom: _controls ? 118 : 28,
                            child: Center(
                              child: Container(
                                padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 4),
                                decoration: BoxDecoration(
                                  color: Colors.black.withValues(alpha: .55),
                                  borderRadius: BorderRadius.circular(4),
                                ),
                                child: Text(
                                  _subText.replaceAll(RegExp(r'<[^>]+>'), ''),
                                  textAlign: TextAlign.center,
                                  style: const TextStyle(
                                    fontSize: 19,
                                    height: 1.3,
                                    fontWeight: FontWeight.w600,
                                    color: Colors.white,
                                  ),
                                ),
                              ),
                            ),
                          ),
                        ],
                      ),
                    ),
                  ),
                if (_countdown != null && p?['next'] != null)
                  _NextUp(
                    next: p!['next'] as Map,
                    seconds: _countdown!,
                    onPlay: _playNext,
                    onCancel: () {
                      _countdownTimer?.cancel();
                      setState(() => _countdown = null);
                    },
                  ),
              ],
            ),
    );
  }

  Widget _controlsLayer(String title, bool ready) {
    final v = _v;
    final dur = ready ? v!.value.duration : Duration.zero;
    final pos = ready ? v!.value.position : Duration.zero;
    final durS = dur.inMilliseconds / 1000;
    final posS = _scrubbing ? _scrubTo : pos.inMilliseconds / 1000;
    double buffered = 0;
    if (ready) {
      for (final r in v!.value.buffered) {
        if (r.start <= pos && r.end.inMilliseconds / 1000 > buffered) buffered = r.end.inMilliseconds / 1000;
      }
    }
    final playing = ready && v!.value.isPlaying;
    final near = durS > 0 && durS - posS < 40 && _p?['next'] != null;
    final subs = (_p?['subs'] as List?) ?? const [];
    return DecoratedBox(
      decoration: const BoxDecoration(
        gradient: LinearGradient(
          begin: Alignment.topCenter,
          end: Alignment.bottomCenter,
          stops: [0, .25, .7, 1],
          colors: [Color(0xB3000000), Color(0x00000000), Color(0x00000000), Color(0xCC000000)],
        ),
      ),
      child: SafeArea(
        child: Padding(
          padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 4),
          child: Column(
            children: [
              Row(
                children: [
                  IconButton(onPressed: () => Navigator.of(context).pop(), icon: const Icon(Icons.arrow_back_rounded)),
                  const SizedBox(width: 4),
                  Expanded(
                    child: Text(
                      title,
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                      style: const TextStyle(fontWeight: FontWeight.w700, fontSize: 16),
                    ),
                  ),
                  if (_audio.length > 1)
                    IconButton(tooltip: 'Audio', onPressed: _audioMenu, icon: const Icon(Icons.translate_rounded)),
                  IconButton(
                    tooltip: 'Subtitles',
                    onPressed: _subsMenu,
                    icon: Icon(
                      _sub >= 0 ? Icons.closed_caption_rounded : Icons.closed_caption_off_outlined,
                      color: subs.isEmpty ? C.muted : null,
                    ),
                  ),
                  if (_qualities.length > 1)
                    IconButton(
                      tooltip: 'Quality',
                      onPressed: _qualityMenu,
                      icon: const Icon(Icons.high_quality_outlined),
                    ),
                ],
              ),
              Expanded(
                child: Row(
                  mainAxisAlignment: MainAxisAlignment.center,
                  children: [
                    _Round(icon: Icons.replay_10_rounded, size: 34, onTap: () => _seekBy(-10)),
                    const SizedBox(width: 44),
                    _Round(icon: playing ? Icons.pause_rounded : Icons.play_arrow_rounded, size: 54, onTap: _playPause),
                    const SizedBox(width: 44),
                    _Round(icon: Icons.forward_10_rounded, size: 34, onTap: () => _seekBy(10)),
                  ],
                ),
              ),
              Row(
                children: [
                  const SizedBox(width: 10),
                  Text(
                    fmtTime(posS),
                    style: const TextStyle(fontSize: 12.5, fontFeatures: [FontFeature.tabularFigures()]),
                  ),
                  Expanded(
                    child: SliderTheme(
                      data: SliderTheme.of(context).copyWith(
                        trackHeight: 3,
                        activeTrackColor: C.red,
                        inactiveTrackColor: Colors.white24,
                        secondaryActiveTrackColor: Colors.white54,
                        thumbColor: C.red,
                        overlayColor: C.red.withValues(alpha: .2),
                        thumbShape: const RoundSliderThumbShape(enabledThumbRadius: 7),
                      ),
                      child: Slider(
                        value: durS > 0 ? posS.clamp(0, durS) : 0,
                        secondaryTrackValue: durS > 0 ? buffered.clamp(0, durS) : 0,
                        max: durS > 0 ? durS : 1,
                        onChangeStart: (x) {
                          _hide?.cancel();
                          setState(() {
                            _scrubbing = true;
                            _scrubTo = x;
                          });
                        },
                        onChanged: (x) => setState(() => _scrubTo = x),
                        onChangeEnd: (x) {
                          _v?.seekTo(Duration(milliseconds: (x * 1000).round()));
                          setState(() => _scrubbing = false);
                          _scheduleHide();
                        },
                      ),
                    ),
                  ),
                  Text(
                    '-${fmtTime((durS - posS).clamp(0, double.infinity))}',
                    style: const TextStyle(fontSize: 12.5, color: C.soft, fontFeatures: [FontFeature.tabularFigures()]),
                  ),
                  if (near) ...[
                    const SizedBox(width: 10),
                    FilledButton.icon(
                      style: FilledButton.styleFrom(
                        minimumSize: const Size(0, 36),
                        backgroundColor: Colors.white,
                        foregroundColor: Colors.black,
                      ),
                      onPressed: _playNext,
                      icon: const Icon(Icons.skip_next_rounded, size: 20),
                      label: const Text('Next episode'),
                    ),
                  ],
                  const SizedBox(width: 10),
                ],
              ),
            ],
          ),
        ),
      ),
    );
  }
}

class _Round extends StatelessWidget {
  const _Round({required this.icon, required this.size, required this.onTap});
  final IconData icon;
  final double size;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    return Pressable(
      onTap: onTap,
      child: Container(
        width: size + 22,
        height: size + 22,
        decoration: BoxDecoration(color: Colors.black.withValues(alpha: .35), shape: BoxShape.circle),
        child: AnimatedSwitcher(
          duration: const Duration(milliseconds: 180),
          transitionBuilder: (c, a) => ScaleTransition(scale: a, child: c),
          child: Icon(icon, key: ValueKey(icon), size: size),
        ),
      ),
    );
  }
}

class _NextUp extends StatelessWidget {
  const _NextUp({required this.next, required this.seconds, required this.onPlay, required this.onCancel});
  final Map next;
  final int seconds;
  final VoidCallback onPlay;
  final VoidCallback onCancel;

  @override
  Widget build(BuildContext context) {
    return Positioned(
      right: 24,
      bottom: 24,
      child: Container(
        width: 300,
        padding: const EdgeInsets.all(12),
        decoration: BoxDecoration(
          color: C.panel,
          borderRadius: BorderRadius.circular(8),
          border: Border.all(color: C.line2),
        ),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          mainAxisSize: MainAxisSize.min,
          children: [
            Text('Next episode in $seconds', style: const TextStyle(color: C.muted, fontSize: 12.5)),
            const SizedBox(height: 4),
            Text(
              'S${next['season'] ?? 1} E${next['episode'] ?? '?'} · ${next['title'] ?? ''}',
              maxLines: 2,
              overflow: TextOverflow.ellipsis,
              style: const TextStyle(fontWeight: FontWeight.w700),
            ),
            const SizedBox(height: 10),
            Row(
              children: [
                Expanded(
                  child: FilledButton(onPressed: onPlay, child: const Text('Play now')),
                ),
                const SizedBox(width: 8),
                Expanded(
                  child: OutlinedButton(onPressed: onCancel, child: const Text('Cancel')),
                ),
              ],
            ),
          ],
        ),
      ),
    );
  }
}

class _Failed extends StatelessWidget {
  const _Failed({required this.message});
  final String message;

  @override
  Widget build(BuildContext context) {
    return SafeArea(
      child: Center(
        child: Padding(
          padding: const EdgeInsets.all(32),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              Text("Can't play this here", style: Theme.of(context).textTheme.headlineMedium),
              const SizedBox(height: 10),
              ConstrainedBox(
                constraints: const BoxConstraints(maxWidth: 520),
                child: Text(
                  message,
                  textAlign: TextAlign.center,
                  style: const TextStyle(color: C.soft),
                ),
              ),
              const SizedBox(height: 18),
              OutlinedButton(onPressed: () => Navigator.of(context).pop(), child: const Text('Back')),
            ],
          ),
        ),
      ),
    );
  }
}
