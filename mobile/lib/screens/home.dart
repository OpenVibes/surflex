import 'package:flutter/material.dart';

import '../api.dart';
import '../nav.dart';
import '../ui.dart';
import 'account.dart';

class HomeScreen extends StatefulWidget {
  const HomeScreen({super.key});

  @override
  State<HomeScreen> createState() => _HomeScreenState();
}

class _HomeScreenState extends State<HomeScreen> {
  final Key _k = UniqueKey();

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      body: Loader<Json>(
        key: _k,
        load: () async {
          await Api.i.mediaBase();
          return Map<String, dynamic>.from(await Api.i.get('/home') as Map);
        },
        builder: (context, data, reload) {
          final hero = data['hero'] as Map?;
          final rows = (data['rows'] as List).cast<Map>();
          return RefreshIndicator(
            color: C.red,
            backgroundColor: C.panel,
            onRefresh: reload,
            child: CustomScrollView(
              slivers: [
                SliverAppBar(
                  floating: true,
                  snap: true,
                  backgroundColor: C.bg.withValues(alpha: .92),
                  titleSpacing: 16,
                  title: const Logo(size: 28),
                  actions: [
                    IconButton(
                      tooltip: 'Account',
                      onPressed: () =>
                          Navigator.of(context).push(MaterialPageRoute(builder: (_) => const AccountScreen())),
                      icon: CircleAvatar(
                        radius: 15,
                        backgroundColor: C.red,
                        child: Text(
                          ((Api.i.me?['name'] as String?)?.trim().isNotEmpty == true
                                  ? Api.i.me!['name'] as String
                                  : '?')
                              .substring(0, 1)
                              .toUpperCase(),
                          style: const TextStyle(fontSize: 13, fontWeight: FontWeight.w800, color: Colors.white),
                        ),
                      ),
                    ),
                    const SizedBox(width: 6),
                  ],
                ),
                if (hero != null) SliverToBoxAdapter(child: _Hero(card: Map<String, dynamic>.from(hero))),
                if (rows.isEmpty && hero == null)
                  const SliverFillRemaining(
                    hasScrollBody: false,
                    child: Center(
                      child: Padding(
                        padding: EdgeInsets.all(32),
                        child: Text(
                          'Nothing here yet. Once the server finds videos in its libraries they show up here.',
                          textAlign: TextAlign.center,
                          style: TextStyle(color: C.soft),
                        ),
                      ),
                    ),
                  ),
                for (final (i, row) in rows.indexed)
                  SliverToBoxAdapter(
                    child: _FadeIn(
                      delay: i * 50,
                      child: Row2(row: Map<String, dynamic>.from(row)),
                    ),
                  ),
                const SliverToBoxAdapter(child: SizedBox(height: 24)),
              ],
            ),
          );
        },
      ),
    );
  }
}

class _Hero extends StatelessWidget {
  const _Hero({required this.card});
  final Json card;

  @override
  Widget build(BuildContext context) {
    final w = MediaQuery.sizeOf(context).width;
    return SizedBox(
      height: w * 1.05,
      child: Stack(
        fit: StackFit.expand,
        children: [
          Art(card['backdrop'] as String?, accent: card['accent'] as String?),
          const DecoratedBox(
            decoration: BoxDecoration(
              gradient: LinearGradient(
                begin: Alignment.topCenter,
                end: Alignment.bottomCenter,
                stops: [0, .35, .72, 1],
                colors: [Color(0x99000000), Color(0x00000000), Color(0xCC0A0A0B), C.bg],
              ),
            ),
          ),
          Positioned(
            left: 20,
            right: 20,
            bottom: 18,
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.center,
              children: [
                Text(
                  card['title'] ?? '',
                  textAlign: TextAlign.center,
                  maxLines: 2,
                  overflow: TextOverflow.ellipsis,
                  style: Theme.of(context).textTheme.headlineLarge?.copyWith(fontSize: 34, height: 1.05),
                ),
                const SizedBox(height: 8),
                Meta([
                  if (card['year'] != null) '${card['year']}',
                  fmtLength(card['duration'] as num?),
                  ...((card['genres'] as List?) ?? []).take(2).map((g) => '$g'),
                  if (card['res'] != null) '${card['res']}',
                  if (card['hdr'] == true) 'HDR',
                ]),
                const SizedBox(height: 16),
                Row(
                  children: [
                    Expanded(
                      child: FilledButton.icon(
                        style: FilledButton.styleFrom(backgroundColor: Colors.white, foregroundColor: Colors.black),
                        onPressed: () => play(context, card['id'] as String),
                        icon: const Icon(Icons.play_arrow_rounded, size: 26),
                        label: Text((card['progress'] as num? ?? 0) > 0 ? 'Resume' : 'Play'),
                      ),
                    ),
                    const SizedBox(width: 10),
                    Expanded(
                      child: FilledButton.icon(
                        style: FilledButton.styleFrom(backgroundColor: Colors.white.withValues(alpha: .18)),
                        onPressed: () => openCard(context, card),
                        icon: const Icon(Icons.info_outline_rounded),
                        label: const Text('More info'),
                      ),
                    ),
                  ],
                ),
              ],
            ),
          ),
        ],
      ),
    );
  }
}

/// One horizontal row of cards with its heading.
class Row2 extends StatelessWidget {
  const Row2({super.key, required this.row});
  final Json row;

  @override
  Widget build(BuildContext context) {
    final items = (row['items'] as List).cast<Map>().map((m) => Map<String, dynamic>.from(m)).toList();
    final photos = row['kind'] == 'photo';
    final w = photos ? 120.0 : 200.0;
    return Padding(
      padding: const EdgeInsets.only(top: 18),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Padding(
            padding: const EdgeInsets.symmetric(horizontal: 16),
            child: Text(row['title'] ?? '', style: Theme.of(context).textTheme.titleMedium?.copyWith(fontSize: 17)),
          ),
          const SizedBox(height: 10),
          SizedBox(
            height: photos ? 120 : w * 9 / 16 + 44,
            child: ListView.separated(
              scrollDirection: Axis.horizontal,
              padding: const EdgeInsets.symmetric(horizontal: 16),
              itemCount: items.length,
              separatorBuilder: (_, _) => const SizedBox(width: 10),
              itemBuilder: (context, i) {
                final c = items[i];
                if (photos) {
                  return Pressable(
                    onTap: () => openCard(context, c),
                    child: ClipRRect(
                      borderRadius: BorderRadius.circular(6),
                      child: SizedBox(width: w, height: w, child: Art(c['card'] as String?)),
                    ),
                  );
                }
                return TitleCard(card: c, width: w, onTap: () => openCard(context, c));
              },
            ),
          ),
        ],
      ),
    );
  }
}

/// Rows slide up and fade in one after another when the page first loads.
class _FadeIn extends StatefulWidget {
  const _FadeIn({required this.child, this.delay = 0});
  final Widget child;
  final int delay;

  @override
  State<_FadeIn> createState() => _FadeInState();
}

class _FadeInState extends State<_FadeIn> {
  bool _on = false;

  @override
  void initState() {
    super.initState();
    Future.delayed(Duration(milliseconds: 30 + widget.delay.clamp(0, 400)), () {
      if (mounted) setState(() => _on = true);
    });
  }

  @override
  Widget build(BuildContext context) {
    return AnimatedOpacity(
      opacity: _on ? 1 : 0,
      duration: const Duration(milliseconds: 420),
      curve: ease,
      child: AnimatedSlide(
        offset: _on ? Offset.zero : const Offset(0, .08),
        duration: const Duration(milliseconds: 520),
        curve: ease,
        child: widget.child,
      ),
    );
  }
}
