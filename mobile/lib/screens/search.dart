// Search covers titles, spoken lines (from subtitles and speech recognition) and on-screen scenes.

import 'dart:async';

import 'package:flutter/material.dart';

import '../api.dart';
import '../nav.dart';
import '../ui.dart';

class SearchScreen extends StatefulWidget {
  const SearchScreen({super.key});

  /// Set by the test hook in main.dart to search as soon as the tab opens.
  static String? testQuery;

  @override
  State<SearchScreen> createState() => _SearchScreenState();
}

class _SearchScreenState extends State<SearchScreen> {
  final _q = TextEditingController();
  Timer? _debounce;
  Json? _r;
  bool _busy = false;
  String? _error;
  int _seq = 0;

  @override
  void initState() {
    super.initState();
    final q = SearchScreen.testQuery;
    if (q != null) {
      _q.text = q;
      _run(q);
    }
  }

  @override
  void dispose() {
    _debounce?.cancel();
    _q.dispose();
    super.dispose();
  }

  void _changed(String v) {
    _debounce?.cancel();
    _debounce = Timer(const Duration(milliseconds: 320), () => _run(v));
  }

  Future<void> _run(String v) async {
    final q = v.trim();
    final seq = ++_seq;
    if (q.isEmpty) {
      return setState(() {
        _r = null;
        _busy = false;
        _error = null;
      });
    }
    setState(() => _busy = true);
    try {
      await Api.i.mediaBase();
      final r = Map<String, dynamic>.from(await Api.i.get('/search?q=${Uri.encodeQueryComponent(q)}') as Map);
      if (seq == _seq && mounted) {
        setState(() {
          _r = r;
          _error = null;
        });
      }
    } catch (e) {
      if (seq == _seq && mounted) setState(() => _error = e.toString());
    } finally {
      if (seq == _seq && mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final r = _r;
    final titles = ((r?['titles'] as List?) ?? const []).cast<Map>().map((m) => Map<String, dynamic>.from(m)).toList();
    final lines = ((r?['lines'] as List?) ?? const []).cast<Map>();
    final scenes = ((r?['scenes'] as List?) ?? const []).cast<Map>();
    final photos = ((r?['photos'] as List?) ?? const []).cast<Map>().map((m) => Map<String, dynamic>.from(m)).toList();
    final w = MediaQuery.sizeOf(context).width;
    final nothing = r != null && titles.isEmpty && lines.isEmpty && scenes.isEmpty && photos.isEmpty;

    return Scaffold(
      appBar: AppBar(
        titleSpacing: 16,
        toolbarHeight: 64,
        title: TextField(
          controller: _q,
          onChanged: _changed,
          onSubmitted: _run,
          textInputAction: TextInputAction.search,
          decoration: InputDecoration(
            hintText: 'Titles, lines of dialogue, scenes…',
            prefixIcon: const Icon(Icons.search_rounded, color: C.muted),
            suffixIcon: _busy
                ? const Padding(
                    padding: EdgeInsets.all(14),
                    child: SizedBox(
                      width: 16,
                      height: 16,
                      child: CircularProgressIndicator(strokeWidth: 2, color: C.red),
                    ),
                  )
                : _q.text.isEmpty
                ? null
                : IconButton(
                    icon: const Icon(Icons.close_rounded, color: C.muted),
                    onPressed: () {
                      _q.clear();
                      _run('');
                    },
                  ),
            isDense: true,
          ),
        ),
      ),
      body: ListView(
        keyboardDismissBehavior: ScrollViewKeyboardDismissBehavior.onDrag,
        padding: const EdgeInsets.fromLTRB(16, 8, 16, 32),
        children: [
          if (r == null && _error == null)
            const Padding(
              padding: EdgeInsets.only(top: 80),
              child: Text(
                'Search finds titles, the words people say in them, and what\'s on screen: try "beach at sunset" or a line you remember.',
                textAlign: TextAlign.center,
                style: TextStyle(color: C.muted, height: 1.5),
              ),
            ),
          if (_error != null)
            Padding(
              padding: const EdgeInsets.only(top: 40),
              child: Text(_error!, textAlign: TextAlign.center),
            ),
          if (nothing)
            Padding(
              padding: const EdgeInsets.only(top: 80),
              child: Text(
                'Nothing matches "${r['q']}".',
                textAlign: TextAlign.center,
                style: const TextStyle(color: C.soft),
              ),
            ),
          if (titles.isNotEmpty) ...[
            const _H('Titles'),
            GridView.count(
              crossAxisCount: (w / 200).floor().clamp(2, 6),
              shrinkWrap: true,
              physics: const NeverScrollableScrollPhysics(),
              padding: EdgeInsets.zero,
              crossAxisSpacing: 12,
              mainAxisSpacing: 16,
              childAspectRatio: 16 / 13.2,
              children: [for (final c in titles) TitleCard(card: c, onTap: () => openCard(context, c))],
            ),
          ],
          if (lines.isNotEmpty) ...[
            const _H('Spoken lines'),
            for (final l in lines)
              _Lines(item: Map<String, dynamic>.from(l['item'] as Map), hits: (l['hits'] as List).cast<Map>()),
          ],
          if (scenes.isNotEmpty) ...[
            const _H('Scenes'),
            GridView.count(
              crossAxisCount: (w / 170).floor().clamp(2, 6),
              shrinkWrap: true,
              physics: const NeverScrollableScrollPhysics(),
              padding: EdgeInsets.zero,
              crossAxisSpacing: 8,
              mainAxisSpacing: 10,
              childAspectRatio: 16 / 12,
              children: [
                for (final s in scenes)
                  Pressable(
                    onTap: () => play(
                      context,
                      (s['item'] is Map ? (s['item'] as Map)['id'] : s['item_id'] ?? s['id']) as String,
                      at: (s['t'] as num?)?.toDouble(),
                    ),
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        ClipRRect(
                          borderRadius: BorderRadius.circular(5),
                          child: AspectRatio(aspectRatio: 16 / 9, child: Art((s['thumb'] ?? s['card']) as String?)),
                        ),
                        const SizedBox(height: 4),
                        Text(
                          '${s['item'] is Map ? (s['item'] as Map)['title'] : (s['title'] ?? '')} · ${fmtTime(s['t'] as num?)}',
                          maxLines: 1,
                          overflow: TextOverflow.ellipsis,
                          style: const TextStyle(fontSize: 12, color: C.soft),
                        ),
                      ],
                    ),
                  ),
              ],
            ),
          ],
          if (photos.isNotEmpty) ...[
            const _H('Photos'),
            GridView.count(
              crossAxisCount: (w / 110).floor().clamp(3, 8),
              shrinkWrap: true,
              physics: const NeverScrollableScrollPhysics(),
              padding: EdgeInsets.zero,
              crossAxisSpacing: 4,
              mainAxisSpacing: 4,
              children: [
                for (final p in photos)
                  Pressable(
                    onTap: () => openCard(context, p),
                    child: ClipRRect(borderRadius: BorderRadius.circular(4), child: Art(p['card'] as String?)),
                  ),
              ],
            ),
          ],
        ],
      ),
    );
  }
}

class _H extends StatelessWidget {
  const _H(this.text);
  final String text;

  @override
  Widget build(BuildContext context) => Padding(
    padding: const EdgeInsets.only(top: 18, bottom: 10),
    child: Text(text, style: Theme.of(context).textTheme.titleMedium?.copyWith(fontSize: 17)),
  );
}

class _Lines extends StatelessWidget {
  const _Lines({required this.item, required this.hits});
  final Json item;
  final List<Map> hits;

  @override
  Widget build(BuildContext context) {
    return Container(
      margin: const EdgeInsets.only(bottom: 10),
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(
        color: C.panel,
        borderRadius: BorderRadius.circular(6),
        border: Border.all(color: C.line),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Pressable(
            onTap: () => openCard(context, item),
            child: Row(
              children: [
                ClipRRect(
                  borderRadius: BorderRadius.circular(4),
                  child: SizedBox(
                    width: 72,
                    height: 40.5,
                    child: Art(item['card'] as String?, accent: item['accent'] as String?),
                  ),
                ),
                const SizedBox(width: 10),
                Expanded(
                  child: Text(
                    item['kind'] == 'episode'
                        ? '${item['series'] ?? ''} · ${episodeLabel(item)}'
                        : '${item['title'] ?? ''}',
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                    style: const TextStyle(fontWeight: FontWeight.w700),
                  ),
                ),
              ],
            ),
          ),
          const SizedBox(height: 6),
          for (final h in hits)
            InkWell(
              borderRadius: BorderRadius.circular(4),
              onTap: () => play(context, item['id'] as String, at: (h['t'] as num).toDouble()),
              child: Padding(
                padding: const EdgeInsets.symmetric(vertical: 6, horizontal: 2),
                child: Row(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    SizedBox(
                      width: 58,
                      child: Text(
                        fmtTime(h['t'] as num),
                        style: const TextStyle(color: C.red, fontWeight: FontWeight.w700, fontSize: 12.5),
                      ),
                    ),
                    Expanded(
                      child: Text(
                        '"${h['text']}"',
                        style: const TextStyle(color: C.soft, fontSize: 13.5, height: 1.35),
                      ),
                    ),
                  ],
                ),
              ),
            ),
        ],
      ),
    );
  }
}
