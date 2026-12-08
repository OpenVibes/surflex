import 'package:flutter/material.dart';

import '../api.dart';
import '../nav.dart';
import '../ui.dart';

class ShowScreen extends StatefulWidget {
  const ShowScreen({super.key, required this.showKey, this.preview});
  final String showKey;
  final Json? preview;

  @override
  State<ShowScreen> createState() => _ShowScreenState();
}

class _ShowScreenState extends State<ShowScreen> {
  Json? _d;
  Object? _error;
  int? _season;

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    try {
      await Api.i.mediaBase();
      final d = Map<String, dynamic>.from(await Api.i.get('/shows/${Uri.encodeComponent(widget.showKey)}') as Map);
      if (!mounted) return;
      setState(() {
        _d = d;
        _error = null;
        final seasons = (d['season_list'] as List).cast<Map>();
        final nextSeason = (d['next'] as Map?)?['season'];
        _season ??= seasons.any((s) => s['season'] == nextSeason)
            ? nextSeason as int?
            : (seasons.isEmpty ? null : seasons.first['season'] as int?);
      });
    } catch (e) {
      if (mounted) setState(() => _error = e);
    }
  }

  Future<void> _play(String id) async {
    await play(context, id);
    _load();
  }

  @override
  Widget build(BuildContext context) {
    final d = _d ?? widget.preview ?? {};
    final w = MediaQuery.sizeOf(context).width;
    final seasons = ((d['season_list'] as List?) ?? const []).cast<Map>();
    final eps =
        (seasons.firstWhere((s) => s['season'] == _season, orElse: () => const {})['episodes'] as List? ?? const [])
            .cast<Map>()
            .map((m) => Map<String, dynamic>.from(m))
            .toList();
    final next = d['next'] as Map?;

    return Scaffold(
      extendBodyBehindAppBar: true,
      appBar: AppBar(backgroundColor: Colors.transparent),
      body: _error != null && _d == null
          ? ErrorView(
              message: _error.toString(),
              onRetry: () {
                setState(() => _error = null);
                _load();
              },
            )
          : RefreshIndicator(
              color: C.red,
              backgroundColor: C.panel,
              onRefresh: _load,
              child: ListView(
                padding: EdgeInsets.zero,
                children: [
                  SizedBox(
                    height: w * 9 / 16,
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
                      ],
                    ),
                  ),
                  Padding(
                    padding: const EdgeInsets.fromLTRB(16, 4, 16, 0),
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Text(
                          d['series'] ?? d['title'] ?? '',
                          style: Theme.of(context).textTheme.headlineMedium?.copyWith(fontSize: 28, height: 1.1),
                        ),
                        const SizedBox(height: 8),
                        Meta([
                          if (d['year'] != null) '${d['year']}',
                          if (d['seasons'] != null) '${d['seasons']} season${d['seasons'] == 1 ? '' : 's'}',
                          if (d['episodes'] != null) '${d['episodes']} episodes',
                          ...((d['genres'] as List?) ?? const []).take(2).map((g) => '$g'),
                        ]),
                        const SizedBox(height: 16),
                        if (next != null)
                          SizedBox(
                            width: double.infinity,
                            child: FilledButton.icon(
                              style: FilledButton.styleFrom(
                                backgroundColor: Colors.white,
                                foregroundColor: Colors.black,
                              ),
                              onPressed: () => _play(next['id'] as String),
                              icon: const Icon(Icons.play_arrow_rounded, size: 28),
                              label: Text('Play S${next['season'] ?? 1} E${next['episode'] ?? 1}'),
                            ),
                          ),
                        if ((d['overview'] ?? '').toString().isNotEmpty) ...[
                          const SizedBox(height: 14),
                          Text('${d['overview']}', style: const TextStyle(color: C.soft, height: 1.5, fontSize: 14.5)),
                        ],
                        const SizedBox(height: 20),
                        if (seasons.length > 1)
                          SizedBox(
                            height: 40,
                            child: ListView.separated(
                              scrollDirection: Axis.horizontal,
                              itemCount: seasons.length,
                              separatorBuilder: (_, _) => const SizedBox(width: 8),
                              itemBuilder: (_, i) {
                                final s = seasons[i]['season'] as int;
                                final on = s == _season;
                                return Pressable(
                                  onTap: () => setState(() => _season = s),
                                  child: AnimatedContainer(
                                    duration: const Duration(milliseconds: 200),
                                    padding: const EdgeInsets.symmetric(horizontal: 16),
                                    alignment: Alignment.center,
                                    decoration: BoxDecoration(
                                      color: on ? C.ink : C.panel,
                                      borderRadius: BorderRadius.circular(20),
                                      border: Border.all(color: on ? Colors.transparent : C.line2),
                                    ),
                                    child: Text(
                                      'Season $s',
                                      style: TextStyle(fontWeight: FontWeight.w700, color: on ? Colors.black : C.soft),
                                    ),
                                  ),
                                );
                              },
                            ),
                          )
                        else if (seasons.isNotEmpty)
                          Text('Season ${seasons.first['season']}', style: Theme.of(context).textTheme.titleMedium),
                        const SizedBox(height: 12),
                        for (final e in eps)
                          _Episode(e: e, onTap: () => openCard(context, e), onPlay: () => _play(e['id'] as String)),
                        SizedBox(height: 32 + MediaQuery.paddingOf(context).bottom),
                      ],
                    ),
                  ),
                ],
              ),
            ),
    );
  }
}

class _Episode extends StatelessWidget {
  const _Episode({required this.e, required this.onTap, required this.onPlay});
  final Json e;
  final VoidCallback onTap;
  final VoidCallback onPlay;

  @override
  Widget build(BuildContext context) {
    final progress = (e['progress'] as num?)?.toDouble() ?? 0;
    return Padding(
      padding: const EdgeInsets.only(bottom: 14),
      child: Pressable(
        onTap: onTap,
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Row(
              children: [
                GestureDetector(
                  onTap: e['playable'] == true ? onPlay : onTap,
                  child: ClipRRect(
                    borderRadius: BorderRadius.circular(5),
                    child: SizedBox(
                      width: 140,
                      height: 78.75,
                      child: Stack(
                        fit: StackFit.expand,
                        children: [
                          Art(e['card'] as String?, accent: e['accent'] as String?),
                          if (e['playable'] == true)
                            Center(
                              child: Container(
                                width: 34,
                                height: 34,
                                decoration: BoxDecoration(
                                  color: Colors.black54,
                                  shape: BoxShape.circle,
                                  border: Border.all(color: Colors.white70),
                                ),
                                child: const Icon(Icons.play_arrow_rounded, size: 22),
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
                ),
                const SizedBox(width: 12),
                Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(
                        '${e['episode'] ?? '?'}. ${e['title'] ?? ''}',
                        maxLines: 2,
                        overflow: TextOverflow.ellipsis,
                        style: const TextStyle(fontWeight: FontWeight.w700, height: 1.25),
                      ),
                      const SizedBox(height: 3),
                      Text(
                        [
                          fmtLength(e['duration'] as num?),
                          if (e['finished'] == true) 'Watched',
                          if (e['playable'] != true) 'Preparing',
                        ].where((s) => s.isNotEmpty).join(' · '),
                        style: const TextStyle(color: C.muted, fontSize: 12.5),
                      ),
                    ],
                  ),
                ),
              ],
            ),
            if ((e['overview'] ?? '').toString().isNotEmpty) ...[
              const SizedBox(height: 6),
              Text(
                '${e['overview']}',
                maxLines: 3,
                overflow: TextOverflow.ellipsis,
                style: const TextStyle(color: C.muted, fontSize: 13, height: 1.4),
              ),
            ],
          ],
        ),
      ),
    );
  }
}
