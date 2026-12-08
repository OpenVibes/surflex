// A title's page: backdrop, play or resume, My list, thumbs, the synopsis, versions, scenes to jump to
// and more like this.

import 'package:flutter/material.dart';

import '../api.dart';
import '../nav.dart';
import '../ui.dart';

class TitleScreen extends StatefulWidget {
  const TitleScreen({super.key, required this.id, this.preview});
  final String id;
  final Json? preview;

  @override
  State<TitleScreen> createState() => _TitleScreenState();
}

class _TitleScreenState extends State<TitleScreen> {
  late final String _id = widget.id;
  Json? _d;
  Object? _error;

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    try {
      await Api.i.mediaBase();
      final d = Map<String, dynamic>.from(await Api.i.get('/items/$_id') as Map);
      if (mounted) {
        setState(() {
          _d = d;
          _error = null;
        });
      }
    } catch (e) {
      if (mounted) setState(() => _error = e);
    }
  }

  Future<void> _toggleList() async {
    final on = _d!['in_list'] == true;
    setState(() => _d!['in_list'] = !on);
    try {
      on ? await Api.i.delete('/items/$_id/mylist') : await Api.i.put('/items/$_id/mylist');
      if (mounted) toast(context, on ? 'Removed from My list' : 'Added to My list');
    } catch (e) {
      if (mounted) {
        setState(() => _d!['in_list'] = on);
        toast(context, e.toString());
      }
    }
  }

  Future<void> _rate(int v) async {
    final old = _d!['rating'];
    final nv = old == v ? 0 : v;
    setState(() => _d!['rating'] = nv);
    try {
      await Api.i.put('/items/$_id/rating', {'value': nv});
    } catch (e) {
      if (mounted) {
        setState(() => _d!['rating'] = old);
        toast(context, e.toString());
      }
    }
  }

  Future<void> _markWatched(bool finished) async {
    try {
      await Api.i.post('/items/$_id/watched?finished=$finished');
      await _load();
      if (mounted) toast(context, finished ? 'Marked as watched' : 'Marked as not watched');
    } catch (e) {
      if (mounted) toast(context, e.toString());
    }
  }

  Future<void> _play({double? at}) async {
    await play(context, _id, at: at);
    _load(); // progress changed
  }

  @override
  Widget build(BuildContext context) {
    final d = _d ?? widget.preview ?? {};
    final w = MediaQuery.sizeOf(context).width;
    final position = (d['position'] as num?)?.toDouble() ?? 0;
    final progress = (d['progress'] as num?)?.toDouble() ?? 0;
    final playable = d['playable'] != false;
    final versions = ((d['versions'] is List) ? d['versions'] as List : const []).cast<Map>();
    final scenes = ((d['scenes'] as List?) ?? const []).cast<Map>();
    final similar = ((d['similar'] as List?) ?? const []).cast<Map>().map((m) => Map<String, dynamic>.from(m)).toList();
    final audio = ((d['audio'] as List?) ?? const []).cast<Map>();
    final subs = ((d['subs'] as List?) ?? const []).cast<Map>();
    final next = d['next_episode'] as Map?;
    final people = ((d['people'] as List?) ?? const []).cast<Object>();

    return Scaffold(
      extendBodyBehindAppBar: true,
      appBar: AppBar(
        backgroundColor: Colors.transparent,
        actions: [
          if (_d != null)
            PopupMenuButton<String>(
              color: C.panel2,
              onSelected: (v) => _markWatched(v == 'watched'),
              itemBuilder: (_) => [
                if (d['finished'] != true) const PopupMenuItem(value: 'watched', child: Text('Mark as watched')),
                if (d['finished'] == true || progress > 0)
                  const PopupMenuItem(value: 'unwatched', child: Text('Mark as not watched')),
              ],
            ),
        ],
      ),
      body: _error != null && _d == null
          ? ErrorView(
              message: _error.toString(),
              onRetry: () {
                setState(() => _error = null);
                _load();
              },
            )
          : ListView(
              padding: EdgeInsets.zero,
              children: [
                SizedBox(
                  height: w * 9 / 16 + MediaQuery.paddingOf(context).top * .5,
                  child: Stack(
                    fit: StackFit.expand,
                    children: [
                      Art((d['backdrop'] ?? d['card']) as String?, accent: d['accent'] as String?),
                      const DecoratedBox(
                        decoration: BoxDecoration(
                          gradient: LinearGradient(
                            begin: Alignment.topCenter,
                            end: Alignment.bottomCenter,
                            stops: [0, .3, .8, 1],
                            colors: [Color(0xAA000000), Color(0x00000000), Color(0x660A0A0B), C.bg],
                          ),
                        ),
                      ),
                      if (playable)
                        Center(
                          child: Pressable(
                            onTap: () => _play(),
                            child: Container(
                              width: 64,
                              height: 64,
                              decoration: BoxDecoration(
                                color: Colors.black.withValues(alpha: .45),
                                shape: BoxShape.circle,
                                border: Border.all(color: Colors.white70, width: 1.5),
                              ),
                              child: const Icon(Icons.play_arrow_rounded, size: 40),
                            ),
                          ),
                        ),
                    ],
                  ),
                ),
                Padding(
                  padding: const EdgeInsets.fromLTRB(16, 4, 16, 0),
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      if (d['kind'] == 'episode' && d['series'] != null)
                        Text(
                          '${d['series']} · ${episodeLabel(d)}',
                          style: const TextStyle(color: C.red, fontWeight: FontWeight.w700, fontSize: 13),
                        ),
                      Text(
                        d['title'] ?? '',
                        style: Theme.of(context).textTheme.headlineMedium?.copyWith(fontSize: 28, height: 1.1),
                      ),
                      const SizedBox(height: 8),
                      Meta([
                        if (d['year'] != null) '${d['year']}',
                        if (d['maturity'] != null && '${d['maturity']}'.isNotEmpty) '${d['maturity']}',
                        fmtLength(d['duration'] as num?),
                        if (d['res'] != null) '${d['res']}',
                        if (d['hdr'] == true) 'HDR',
                        if (d['edition'] != null && '${d['edition']}'.isNotEmpty) '${d['edition']}',
                      ]),
                      const SizedBox(height: 16),
                      if (playable)
                        SizedBox(
                          width: double.infinity,
                          child: FilledButton.icon(
                            style: FilledButton.styleFrom(backgroundColor: Colors.white, foregroundColor: Colors.black),
                            onPressed: () => _play(),
                            icon: const Icon(Icons.play_arrow_rounded, size: 28),
                            label: Text(
                              position > 30 && d['finished'] != true ? 'Resume from ${fmtTime(position)}' : 'Play',
                            ),
                          ),
                        )
                      else
                        Container(
                          width: double.infinity,
                          padding: const EdgeInsets.all(14),
                          decoration: BoxDecoration(
                            color: C.panel,
                            borderRadius: BorderRadius.circular(6),
                            border: Border.all(color: C.line2),
                          ),
                          child: Text(
                            d['error'] != null
                                ? 'This one failed to prepare: ${d['error']}'
                                : 'Still being prepared. Check back in a few minutes.',
                            style: const TextStyle(color: C.soft),
                          ),
                        ),
                      if (progress > 0 && d['finished'] != true) ...[
                        const SizedBox(height: 10),
                        ClipRRect(
                          borderRadius: BorderRadius.circular(2),
                          child: LinearProgressIndicator(
                            value: progress,
                            minHeight: 3,
                            color: C.red,
                            backgroundColor: Colors.white24,
                          ),
                        ),
                      ],
                      if (next != null) ...[
                        const SizedBox(height: 10),
                        SizedBox(
                          width: double.infinity,
                          child: OutlinedButton.icon(
                            onPressed: () => Navigator.of(
                              context,
                            ).pushReplacement(MaterialPageRoute(builder: (_) => TitleScreen(id: next['id'] as String))),
                            icon: const Icon(Icons.skip_next_rounded),
                            label: Text('Next: S${next['season']} E${next['episode']}'),
                          ),
                        ),
                      ],
                      const SizedBox(height: 14),
                      Row(
                        mainAxisAlignment: MainAxisAlignment.spaceAround,
                        children: [
                          _Action(
                            icon: d['in_list'] == true ? Icons.check_rounded : Icons.add_rounded,
                            label: 'My list',
                            on: d['in_list'] == true,
                            onTap: _d == null ? null : _toggleList,
                          ),
                          _Action(
                            icon: d['rating'] == 1 ? Icons.thumb_up_alt_rounded : Icons.thumb_up_alt_outlined,
                            label: 'Like',
                            on: d['rating'] == 1,
                            onTap: _d == null ? null : () => _rate(1),
                          ),
                          _Action(
                            icon: d['rating'] == -1 ? Icons.thumb_down_alt_rounded : Icons.thumb_down_alt_outlined,
                            label: 'Not for me',
                            on: d['rating'] == -1,
                            onTap: _d == null ? null : () => _rate(-1),
                          ),
                          if (d['show'] != null && d['kind'] == 'episode')
                            _Action(
                              icon: Icons.video_library_outlined,
                              label: 'All episodes',
                              onTap: () => openCard(context, {
                                'kind': 'show',
                                'show': d['show'],
                                'id': d['id'],
                                'title': d['series'],
                              }),
                            ),
                        ],
                      ),
                      if ((d['overview'] ?? '').toString().isNotEmpty) ...[
                        const SizedBox(height: 16),
                        Text('${d['overview']}', style: const TextStyle(color: C.soft, height: 1.5, fontSize: 14.5)),
                      ],
                      if (((d['genres'] as List?) ?? const []).isNotEmpty ||
                          (d['mood'] ?? '').toString().isNotEmpty) ...[
                        const SizedBox(height: 12),
                        Text.rich(
                          TextSpan(
                            children: [
                              if (((d['genres'] as List?) ?? const []).isNotEmpty) ...[
                                const TextSpan(
                                  text: 'Genres  ',
                                  style: TextStyle(color: C.muted),
                                ),
                                TextSpan(text: (d['genres'] as List).join(', ')),
                              ],
                              if ((d['mood'] ?? '').toString().isNotEmpty) ...[
                                const TextSpan(
                                  text: '\nMood  ',
                                  style: TextStyle(color: C.muted),
                                ),
                                TextSpan(text: '${d['mood']}'),
                              ],
                            ],
                          ),
                          style: const TextStyle(fontSize: 13, height: 1.6),
                        ),
                      ],
                      if (people.isNotEmpty) ...[
                        const SizedBox(height: 4),
                        Text.rich(
                          TextSpan(
                            children: [
                              const TextSpan(
                                text: 'Cast  ',
                                style: TextStyle(color: C.muted),
                              ),
                              TextSpan(text: people.take(6).map((p) => p is Map ? (p['name'] ?? '') : '$p').join(', ')),
                            ],
                          ),
                          style: const TextStyle(fontSize: 13, height: 1.6),
                        ),
                      ],
                      if (audio.isNotEmpty || subs.isNotEmpty) ...[
                        const SizedBox(height: 4),
                        Text.rich(
                          TextSpan(
                            children: [
                              if (audio.isNotEmpty) ...[
                                const TextSpan(
                                  text: 'Audio  ',
                                  style: TextStyle(color: C.muted),
                                ),
                                TextSpan(
                                  text: audio
                                      .map((a) => a['label'] ?? a['lang'] ?? '')
                                      .where((s) => '$s'.isNotEmpty)
                                      .join(', '),
                                ),
                              ],
                              if (subs.isNotEmpty) ...[
                                const TextSpan(
                                  text: '\nSubtitles  ',
                                  style: TextStyle(color: C.muted),
                                ),
                                TextSpan(
                                  text: subs
                                      .map((a) => a['label'] ?? a['lang'] ?? '')
                                      .where((s) => '$s'.isNotEmpty)
                                      .toSet()
                                      .join(', '),
                                ),
                              ],
                            ],
                          ),
                          style: const TextStyle(fontSize: 13, height: 1.6),
                        ),
                      ],
                      if (versions.length > 1) ...[
                        const _Heading('Versions'),
                        for (final v in versions)
                          _VersionTile(
                            v: Map<String, dynamic>.from(v),
                            onTap: v['current'] == true
                                ? null
                                : () => Navigator.of(context).pushReplacement(
                                    MaterialPageRoute(builder: (_) => TitleScreen(id: v['id'] as String)),
                                  ),
                          ),
                      ],
                      if (scenes.isNotEmpty && playable) ...[
                        const _Heading('Scenes'),
                        SizedBox(
                          height: 104,
                          child: ListView.separated(
                            scrollDirection: Axis.horizontal,
                            itemCount: scenes.length,
                            separatorBuilder: (_, _) => const SizedBox(width: 8),
                            itemBuilder: (_, i) {
                              final s = scenes[i];
                              return Pressable(
                                onTap: () => _play(at: (s['t'] as num).toDouble()),
                                child: Column(
                                  crossAxisAlignment: CrossAxisAlignment.start,
                                  children: [
                                    ClipRRect(
                                      borderRadius: BorderRadius.circular(5),
                                      child: SizedBox(width: 136, height: 76.5, child: Art(s['thumb'] as String?)),
                                    ),
                                    const SizedBox(height: 4),
                                    Text(fmtTime(s['t'] as num), style: const TextStyle(color: C.muted, fontSize: 12)),
                                  ],
                                ),
                              );
                            },
                          ),
                        ),
                      ],
                      if (similar.isNotEmpty) ...[
                        const _Heading('More like this'),
                        GridView.count(
                          crossAxisCount: (w / 200).floor().clamp(2, 6),
                          shrinkWrap: true,
                          physics: const NeverScrollableScrollPhysics(),
                          padding: EdgeInsets.zero,
                          crossAxisSpacing: 12,
                          mainAxisSpacing: 16,
                          childAspectRatio: 16 / 13.2,
                          children: [for (final c in similar) TitleCard(card: c, onTap: () => openCard(context, c))],
                        ),
                      ],
                      SizedBox(height: 32 + MediaQuery.paddingOf(context).bottom),
                    ],
                  ),
                ),
              ],
            ),
    );
  }
}

class _Heading extends StatelessWidget {
  const _Heading(this.text);
  final String text;

  @override
  Widget build(BuildContext context) => Padding(
    padding: const EdgeInsets.only(top: 26, bottom: 10),
    child: Text(text, style: Theme.of(context).textTheme.titleMedium?.copyWith(fontSize: 17)),
  );
}

class _Action extends StatelessWidget {
  const _Action({required this.icon, required this.label, this.onTap, this.on = false});
  final IconData icon;
  final String label;
  final VoidCallback? onTap;
  final bool on;

  @override
  Widget build(BuildContext context) {
    return Pressable(
      onTap: onTap,
      child: SizedBox(
        width: 84,
        child: Column(
          children: [
            AnimatedSwitcher(
              duration: const Duration(milliseconds: 260),
              transitionBuilder: (c, a) => ScaleTransition(
                scale: CurvedAnimation(parent: a, curve: spring),
                child: c,
              ),
              child: Icon(icon, key: ValueKey(icon), size: 26, color: on ? C.red : C.ink),
            ),
            const SizedBox(height: 5),
            Text(label, style: const TextStyle(fontSize: 11.5, color: C.soft)),
          ],
        ),
      ),
    );
  }
}

class _VersionTile extends StatelessWidget {
  const _VersionTile({required this.v, this.onTap});
  final Json v;
  final VoidCallback? onTap;

  @override
  Widget build(BuildContext context) {
    final size = (v['size'] as num?)?.toDouble() ?? 0;
    final gb = size > 0 ? '${(size / 1e9).toStringAsFixed(1)} GB' : '';
    return Padding(
      padding: const EdgeInsets.only(bottom: 8),
      child: Pressable(
        onTap: onTap,
        child: Container(
          padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 12),
          decoration: BoxDecoration(
            color: C.panel,
            borderRadius: BorderRadius.circular(6),
            border: Border.all(color: v['current'] == true ? C.red : C.line2),
          ),
          child: Row(
            children: [
              Expanded(
                child: Text('${v['edition'] ?? 'Original'}', style: const TextStyle(fontWeight: FontWeight.w700)),
              ),
              Meta([if (v['res'] != null) '${v['res']}', '${v['vcodec'] ?? ''}'.toUpperCase(), gb]),
              if (v['current'] == true) ...[
                const SizedBox(width: 8),
                const Icon(Icons.check_rounded, color: C.red, size: 20),
              ],
            ],
          ),
        ),
      ),
    );
  }
}
