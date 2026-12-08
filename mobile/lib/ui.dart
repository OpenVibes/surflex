// Surflex's look on phones: near-black and one red, flat surfaces, tight corners. The pictures carry
// the colour; motion is quick and springy and stays out of their way.

import 'package:cached_network_image/cached_network_image.dart';
import 'package:flutter/material.dart';

import 'api.dart';

class C {
  static const bg = Color(0xFF0A0A0B);
  static const bg2 = Color(0xFF101011);
  static const panel = Color(0xFF151516);
  static const panel2 = Color(0xFF1E1E20);
  static const line = Color(0x14FFFFFF);
  static const line2 = Color(0x26FFFFFF);
  static const ink = Color(0xFFF5F5F6);
  static const soft = Color(0xFFCFCFD3);
  static const muted = Color(0xFF8E8E96);
  static const red = Color(0xFFF0261A);
  static const redHi = Color(0xFFFF3D2E);
  static const redDeep = Color(0xFFB3080E);
  static const ok = Color(0xFF46D369);
  static const gold = Color(0xFFF5C451);
}

const spring = Cubic(.34, 1.4, .5, 1);
const ease = Cubic(.2, .8, .2, 1);

ThemeData surflexTheme() {
  final base = ThemeData(brightness: Brightness.dark, useMaterial3: true);
  final text = base.textTheme.apply(bodyColor: C.ink, displayColor: C.ink);
  return base.copyWith(
    scaffoldBackgroundColor: C.bg,
    colorScheme: const ColorScheme.dark(
      primary: C.red,
      onPrimary: Colors.white,
      secondary: C.red,
      surface: C.panel,
      onSurface: C.ink,
      error: Color(0xFFFF5A4A),
    ),
    textTheme: text.copyWith(
      headlineLarge: text.headlineLarge?.copyWith(fontWeight: FontWeight.w800, letterSpacing: -1),
      headlineMedium: text.headlineMedium?.copyWith(fontWeight: FontWeight.w800, letterSpacing: -.8),
      titleLarge: text.titleLarge?.copyWith(fontWeight: FontWeight.w700, letterSpacing: -.4),
      titleMedium: text.titleMedium?.copyWith(fontWeight: FontWeight.w700, letterSpacing: -.2),
    ),
    appBarTheme: const AppBarTheme(backgroundColor: C.bg, surfaceTintColor: Colors.transparent, elevation: 0),
    splashFactory: InkSparkle.splashFactory,
    inputDecorationTheme: InputDecorationTheme(
      filled: true,
      fillColor: C.panel,
      hintStyle: const TextStyle(color: C.muted),
      labelStyle: const TextStyle(color: C.muted),
      contentPadding: const EdgeInsets.symmetric(horizontal: 14, vertical: 14),
      border: OutlineInputBorder(
        borderRadius: BorderRadius.circular(6),
        borderSide: const BorderSide(color: C.line2),
      ),
      enabledBorder: OutlineInputBorder(
        borderRadius: BorderRadius.circular(6),
        borderSide: const BorderSide(color: C.line2),
      ),
      focusedBorder: OutlineInputBorder(
        borderRadius: BorderRadius.circular(6),
        borderSide: const BorderSide(color: C.red, width: 1.5),
      ),
    ),
    filledButtonTheme: FilledButtonThemeData(
      style: FilledButton.styleFrom(
        backgroundColor: C.red,
        foregroundColor: Colors.white,
        minimumSize: const Size(0, 46),
        shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(6)),
        textStyle: const TextStyle(fontWeight: FontWeight.w700, fontSize: 15),
      ),
    ),
    outlinedButtonTheme: OutlinedButtonThemeData(
      style: OutlinedButton.styleFrom(
        foregroundColor: C.ink,
        minimumSize: const Size(0, 46),
        side: const BorderSide(color: C.line2),
        shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(6)),
        textStyle: const TextStyle(fontWeight: FontWeight.w700, fontSize: 15),
      ),
    ),
    chipTheme: base.chipTheme.copyWith(
      backgroundColor: C.panel,
      selectedColor: C.ink,
      side: const BorderSide(color: C.line2),
      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(20)),
      labelStyle: const TextStyle(fontWeight: FontWeight.w600),
    ),
    bottomSheetTheme: const BottomSheetThemeData(backgroundColor: C.panel, surfaceTintColor: Colors.transparent),
    snackBarTheme: const SnackBarThemeData(
      backgroundColor: C.panel2,
      contentTextStyle: TextStyle(color: C.ink),
      behavior: SnackBarBehavior.floating,
    ),
    pageTransitionsTheme: const PageTransitionsTheme(
      builders: {TargetPlatform.android: FadeForwardsPageTransitionsBuilder()},
    ),
  );
}

void toast(BuildContext context, String msg) {
  ScaffoldMessenger.of(context)
    ..hideCurrentSnackBar()
    ..showSnackBar(SnackBar(content: Text(msg), duration: const Duration(seconds: 3)));
}

String fmtTime(num? seconds) {
  if (seconds == null) return '';
  final s = seconds.round();
  final h = s ~/ 3600, m = (s % 3600) ~/ 60, sec = s % 60;
  return h > 0
      ? '$h:${m.toString().padLeft(2, '0')}:${sec.toString().padLeft(2, '0')}'
      : '$m:${sec.toString().padLeft(2, '0')}';
}

String fmtLength(num? seconds) {
  if (seconds == null || seconds <= 0) return '';
  final m = (seconds / 60).round();
  if (m < 60) return '${m}m';
  return '${m ~/ 60}h ${m % 60}m';
}

String episodeLabel(Json c) {
  final s = c['season'], e = c['episode'];
  if (s == null && e == null) return '';
  return 'S${s ?? 1} E${e ?? '?'}';
}

/// A catalogue picture. Cached under its path without the signed prefix, so a new media token doesn't
/// download every picture again.
class Art extends StatelessWidget {
  const Art(this.path, {super.key, this.fit = BoxFit.cover, this.accent});
  final String? path;
  final BoxFit fit;
  final String? accent;

  @override
  Widget build(BuildContext context) {
    final url = Api.i.pic(path);
    final fallback = Container(
      decoration: BoxDecoration(
        gradient: LinearGradient(
          begin: Alignment.topLeft,
          end: Alignment.bottomRight,
          colors: [_accent(accent) ?? C.panel2, C.panel],
        ),
      ),
    );
    if (url == null) return fallback;
    return CachedNetworkImage(
      imageUrl: url,
      cacheKey: '${Api.i.server}/$path',
      fit: fit,
      fadeInDuration: const Duration(milliseconds: 220),
      placeholder: (_, _) => fallback,
      errorWidget: (_, _, _) => fallback,
    );
  }
}

Color? _accent(String? hex) {
  if (hex == null || !hex.startsWith('#') || hex.length != 7) return null;
  final v = int.tryParse(hex.substring(1), radix: 16);
  return v == null ? null : Color(0xFF000000 | v).withValues(alpha: .55);
}

/// Shrinks a little under the finger and springs back: the motion every card and button shares.
class Pressable extends StatefulWidget {
  const Pressable({super.key, required this.child, this.onTap, this.onLongPress});
  final Widget child;
  final VoidCallback? onTap;
  final VoidCallback? onLongPress;

  @override
  State<Pressable> createState() => _PressableState();
}

class _PressableState extends State<Pressable> {
  bool _down = false;

  @override
  Widget build(BuildContext context) {
    return GestureDetector(
      behavior: HitTestBehavior.opaque,
      onTapDown: (_) => setState(() => _down = true),
      onTapCancel: () => setState(() => _down = false),
      onTapUp: (_) => setState(() => _down = false),
      onTap: widget.onTap,
      onLongPress: widget.onLongPress,
      child: AnimatedScale(
        scale: _down ? .955 : 1,
        duration: Duration(milliseconds: _down ? 90 : 380),
        curve: _down ? Curves.easeOut : spring,
        child: widget.child,
      ),
    );
  }
}

/// A 16:9 title card with its progress bar and badges.
class TitleCard extends StatelessWidget {
  const TitleCard({super.key, required this.card, required this.onTap, this.width, this.showTitle = true});
  final Json card;
  final VoidCallback onTap;
  final double? width;
  final bool showTitle;

  @override
  Widget build(BuildContext context) {
    final progress = (card['progress'] as num?)?.toDouble() ?? 0;
    final kind = card['kind'];
    final sub = kind == 'show'
        ? '${card['seasons'] ?? 1} season${card['seasons'] == 1 ? '' : 's'} · ${card['episodes']} ep'
        : kind == 'episode'
        ? '${episodeLabel(card)} · ${card['series'] ?? ''}'
        : [
            if (card['year'] != null) '${card['year']}',
            fmtLength(card['duration'] as num?),
          ].where((s) => s.isNotEmpty).join(' · ');
    return SizedBox(
      width: width,
      child: Pressable(
        onTap: onTap,
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          mainAxisSize: MainAxisSize.min,
          children: [
            ClipRRect(
              borderRadius: BorderRadius.circular(6),
              child: AspectRatio(
                aspectRatio: 16 / 9,
                child: Stack(
                  fit: StackFit.expand,
                  children: [
                    Art(card['card'] as String?, accent: card['accent'] as String?),
                    if (card['card'] == null)
                      Padding(
                        padding: const EdgeInsets.all(10),
                        child: Align(
                          alignment: Alignment.bottomLeft,
                          child: Text(
                            card['title'] ?? '',
                            maxLines: 2,
                            overflow: TextOverflow.ellipsis,
                            style: const TextStyle(fontWeight: FontWeight.w800, fontSize: 15, letterSpacing: -.3),
                          ),
                        ),
                      ),
                    Positioned(
                      top: 6,
                      left: 6,
                      child: Row(
                        children: [
                          if (card['new_episode'] == true) const Badge2('NEW EPISODE', color: C.red),
                          if (card['playable'] == false && kind != 'show') const Badge2('PREPARING'),
                          if (card['hdr'] == true) const Badge2('HDR'),
                        ],
                      ),
                    ),
                    if (progress > 0)
                      Positioned(
                        left: 0,
                        right: 0,
                        bottom: 0,
                        child: Container(
                          height: 3,
                          color: Colors.white24,
                          alignment: Alignment.centerLeft,
                          child: FractionallySizedBox(
                            widthFactor: progress.clamp(0, 1),
                            child: Container(color: C.red),
                          ),
                        ),
                      ),
                  ],
                ),
              ),
            ),
            if (showTitle) ...[
              const SizedBox(height: 7),
              Text(
                kind == 'episode' ? (card['title'] ?? '') : (card['title'] ?? ''),
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
                style: const TextStyle(fontWeight: FontWeight.w700, fontSize: 13.5, letterSpacing: -.2),
              ),
              if (sub.isNotEmpty)
                Text(
                  sub,
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
                  style: const TextStyle(color: C.muted, fontSize: 12),
                ),
            ],
          ],
        ),
      ),
    );
  }
}

class Badge2 extends StatelessWidget {
  const Badge2(this.text, {super.key, this.color});
  final String text;
  final Color? color;

  @override
  Widget build(BuildContext context) {
    return Container(
      margin: const EdgeInsets.only(right: 4),
      padding: const EdgeInsets.symmetric(horizontal: 5, vertical: 2),
      decoration: BoxDecoration(
        color: color ?? Colors.black.withValues(alpha: .65),
        borderRadius: BorderRadius.circular(3),
      ),
      child: Text(text, style: const TextStyle(fontSize: 9.5, fontWeight: FontWeight.w800, letterSpacing: .4)),
    );
  }
}

class Meta extends StatelessWidget {
  const Meta(this.parts, {super.key});
  final List<String> parts;

  @override
  Widget build(BuildContext context) {
    final p = parts.where((s) => s.isNotEmpty).toSet().toList();
    return Wrap(
      spacing: 8,
      runSpacing: 4,
      crossAxisAlignment: WrapCrossAlignment.center,
      children: [
        for (var i = 0; i < p.length; i++) ...[
          if (p[i] == 'HDR' || RegExp(r'^\d+[pK]$|^4K$').hasMatch(p[i]))
            Container(
              padding: const EdgeInsets.symmetric(horizontal: 5, vertical: 1),
              decoration: BoxDecoration(
                border: Border.all(color: C.line2),
                borderRadius: BorderRadius.circular(3),
              ),
              child: Text(
                p[i],
                style: const TextStyle(fontSize: 11, fontWeight: FontWeight.w700, color: C.soft),
              ),
            )
          else
            Text(p[i], style: const TextStyle(color: C.soft, fontSize: 13)),
        ],
      ],
    );
  }
}

/// Logo: the user's icon artwork and the wordmark.
class Logo extends StatelessWidget {
  const Logo({super.key, this.size = 30});
  final double size;

  @override
  Widget build(BuildContext context) {
    return Row(
      mainAxisSize: MainAxisSize.min,
      children: [
        ClipRRect(
          borderRadius: BorderRadius.circular(size * .22),
          child: Image.asset('assets/icon.png', width: size, height: size),
        ),
        SizedBox(width: size * .32),
        Text(
          'Surflex',
          style: TextStyle(fontSize: size * .68, fontWeight: FontWeight.w800, letterSpacing: -size * .03),
        ),
      ],
    );
  }
}

class ErrorView extends StatelessWidget {
  const ErrorView({super.key, required this.message, required this.onRetry});
  final String message;
  final VoidCallback onRetry;

  @override
  Widget build(BuildContext context) {
    return Center(
      child: Padding(
        padding: const EdgeInsets.all(32),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            const Icon(Icons.cloud_off_rounded, size: 40, color: C.muted),
            const SizedBox(height: 12),
            Text(
              message,
              textAlign: TextAlign.center,
              style: const TextStyle(color: C.soft),
            ),
            const SizedBox(height: 16),
            OutlinedButton(onPressed: onRetry, child: const Text('Try again')),
          ],
        ),
      ),
    );
  }
}

/// Loads a JSON resource and rebuilds; pull to refresh.
class Loader<T> extends StatefulWidget {
  const Loader({super.key, required this.load, required this.builder});
  final Future<T> Function() load;
  final Widget Function(BuildContext, T, Future<void> Function() reload) builder;

  @override
  State<Loader<T>> createState() => _LoaderState<T>();
}

class _LoaderState<T> extends State<Loader<T>> {
  T? _data;
  Object? _error;

  @override
  void initState() {
    super.initState();
    _reload();
  }

  Future<void> _reload() async {
    try {
      final d = await widget.load();
      if (mounted) {
        setState(() {
          _data = d;
          _error = null;
        });
      }
    } catch (e) {
      if (mounted) setState(() => _error = e);
    }
  }

  @override
  Widget build(BuildContext context) {
    if (_data != null) return widget.builder(context, _data as T, _reload);
    if (_error != null) {
      return ErrorView(
        message: _error.toString(),
        onRetry: () {
          setState(() => _error = null);
          _reload();
        },
      );
    }
    return const Center(
      child: SizedBox(width: 26, height: 26, child: CircularProgressIndicator(strokeWidth: 2.5, color: C.red)),
    );
  }
}
