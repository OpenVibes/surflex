import 'package:flutter/material.dart';

import '../api.dart';
import '../nav.dart';
import '../ui.dart';

const _kinds = [('movie', 'Movies'), ('show', 'TV shows'), ('video', 'Home videos'), ('photo', 'Photos')];
const _sorts = [('added', 'Recently added'), ('title', 'A to Z'), ('year', 'Release year'), ('length', 'Length')];

class BrowseScreen extends StatefulWidget {
  const BrowseScreen({super.key});

  @override
  State<BrowseScreen> createState() => _BrowseScreenState();
}

class _BrowseScreenState extends State<BrowseScreen> {
  String _kind = 'movie';
  String _sort = 'added';
  String? _genre;
  List<Json> _genres = [];

  @override
  void initState() {
    super.initState();
    Api.i
        .get('/genres')
        .then((g) {
          if (mounted) {
            setState(() => _genres = (g as List).cast<Map>().map((m) => Map<String, dynamic>.from(m)).toList());
          }
        })
        .catchError((_) {});
  }

  @override
  Widget build(BuildContext context) {
    final q =
        'kind=$_kind&sort=$_sort${_genre != null && _kind == 'movie' ? '&genre=${Uri.encodeQueryComponent(_genre!)}' : ''}';
    return Scaffold(
      appBar: AppBar(
        title: const Text('Browse', style: TextStyle(fontWeight: FontWeight.w800, letterSpacing: -.5)),
        actions: [
          if (_kind != 'show')
            PopupMenuButton<String>(
              tooltip: 'Sort',
              icon: const Icon(Icons.sort_rounded),
              color: C.panel2,
              initialValue: _sort,
              onSelected: (v) => setState(() => _sort = v),
              itemBuilder: (_) => [
                for (final (k, label) in _sorts)
                  if (k != 'year' || _kind == 'movie')
                    PopupMenuItem(value: k, child: Text(k == 'added' && _kind != 'movie' ? 'Newest' : label)),
              ],
            ),
        ],
        bottom: PreferredSize(
          preferredSize: Size.fromHeight(_kind == 'movie' && _genres.isNotEmpty ? 96 : 52),
          child: Column(
            children: [
              _Chips(
                items: _kinds,
                selected: _kind,
                onSelect: (k) => setState(() {
                  _kind = k;
                  _genre = null;
                  if (k != 'movie' && _sort == 'year') _sort = 'added';
                }),
              ),
              if (_kind == 'movie' && _genres.isNotEmpty)
                _Chips(
                  items: [('', 'All genres'), for (final g in _genres) ('${g['name']}', '${g['name']}')],
                  selected: _genre ?? '',
                  small: true,
                  onSelect: (g) => setState(() => _genre = g.isEmpty ? null : g),
                ),
            ],
          ),
        ),
      ),
      body: Loader<List<Json>>(
        key: ValueKey(q),
        load: () async {
          await Api.i.mediaBase();
          final sort = _kind == 'video' || _kind == 'photo' ? (_sort == 'added' ? 'taken' : _sort) : _sort;
          final list = await Api.i.get('/browse?${q.replaceFirst('sort=$_sort', 'sort=$sort')}') as List;
          return list.cast<Map>().map((m) => Map<String, dynamic>.from(m)).toList();
        },
        builder: (context, items, reload) => CardGrid(items: items, onRefresh: reload, photos: _kind == 'photo'),
      ),
    );
  }
}

class _Chips extends StatelessWidget {
  const _Chips({required this.items, required this.selected, required this.onSelect, this.small = false});
  final List<(String, String)> items;
  final String selected;
  final ValueChanged<String> onSelect;
  final bool small;

  @override
  Widget build(BuildContext context) {
    return SizedBox(
      height: small ? 44 : 52,
      child: ListView.separated(
        scrollDirection: Axis.horizontal,
        padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 6),
        itemCount: items.length,
        separatorBuilder: (_, _) => const SizedBox(width: 8),
        itemBuilder: (_, i) {
          final (k, label) = items[i];
          final on = k == selected;
          return Pressable(
            onTap: () => onSelect(k),
            child: AnimatedContainer(
              duration: const Duration(milliseconds: 200),
              curve: ease,
              padding: EdgeInsets.symmetric(horizontal: small ? 12 : 15),
              alignment: Alignment.center,
              decoration: BoxDecoration(
                color: on ? (small ? C.red : C.ink) : C.panel,
                border: Border.all(color: on ? Colors.transparent : C.line2),
                borderRadius: BorderRadius.circular(20),
              ),
              child: Text(
                label,
                style: TextStyle(
                  fontSize: small ? 12.5 : 14,
                  fontWeight: FontWeight.w700,
                  color: on ? (small ? Colors.white : Colors.black) : C.soft,
                ),
              ),
            ),
          );
        },
      ),
    );
  }
}

class CardGrid extends StatelessWidget {
  const CardGrid({super.key, required this.items, required this.onRefresh, this.photos = false, this.empty});
  final List<Json> items;
  final Future<void> Function() onRefresh;
  final bool photos;
  final String? empty;

  @override
  Widget build(BuildContext context) {
    final w = MediaQuery.sizeOf(context).width;
    final cols = photos ? (w / 120).floor().clamp(3, 8) : (w / 220).floor().clamp(2, 6);
    return RefreshIndicator(
      color: C.red,
      backgroundColor: C.panel,
      onRefresh: onRefresh,
      child: items.isEmpty
          ? ListView(
              children: [
                Padding(
                  padding: const EdgeInsets.fromLTRB(32, 120, 32, 32),
                  child: Text(
                    empty ?? 'Nothing here yet.',
                    textAlign: TextAlign.center,
                    style: const TextStyle(color: C.soft),
                  ),
                ),
              ],
            )
          : GridView.builder(
              padding: const EdgeInsets.fromLTRB(16, 12, 16, 24),
              gridDelegate: SliverGridDelegateWithFixedCrossAxisCount(
                crossAxisCount: cols,
                crossAxisSpacing: photos ? 4 : 12,
                mainAxisSpacing: photos ? 4 : 16,
                childAspectRatio: photos ? 1 : 16 / 13.2,
              ),
              itemCount: items.length,
              itemBuilder: (context, i) {
                final c = items[i];
                if (photos) {
                  return Pressable(
                    onTap: () => openCard(context, c),
                    child: ClipRRect(borderRadius: BorderRadius.circular(4), child: Art(c['card'] as String?)),
                  );
                }
                return TitleCard(card: c, onTap: () => openCard(context, c));
              },
            ),
    );
  }
}

class MyListScreen extends StatefulWidget {
  const MyListScreen({super.key});

  @override
  State<MyListScreen> createState() => _MyListScreenState();
}

class _MyListScreenState extends State<MyListScreen> {
  Key _k = UniqueKey();

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(
        title: const Text('My list', style: TextStyle(fontWeight: FontWeight.w800, letterSpacing: -.5)),
        actions: [
          IconButton(onPressed: () => setState(() => _k = UniqueKey()), icon: const Icon(Icons.refresh_rounded)),
        ],
      ),
      body: Loader<List<Json>>(
        key: _k,
        load: () async {
          await Api.i.mediaBase();
          final list = await Api.i.get('/mylist') as List;
          return list.cast<Map>().map((m) => Map<String, dynamic>.from(m)).toList();
        },
        builder: (context, items, reload) => CardGrid(
          items: items,
          onRefresh: reload,
          empty: 'Titles you add with the + button on a title page show up here.',
        ),
      ),
    );
  }
}
