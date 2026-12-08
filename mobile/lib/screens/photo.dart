import 'package:flutter/material.dart';

import '../api.dart';
import '../ui.dart';

class PhotoScreen extends StatelessWidget {
  const PhotoScreen({super.key, required this.card});
  final Json card;

  @override
  Widget build(BuildContext context) {
    final taken = card['taken'] as num?;
    final when = taken == null
        ? ''
        : DateTime.fromMillisecondsSinceEpoch((taken * 1000).round()).toLocal().toString().substring(0, 16);
    return Scaffold(
      backgroundColor: Colors.black,
      extendBodyBehindAppBar: true,
      appBar: AppBar(
        backgroundColor: Colors.black38,
        title: Text(when.isNotEmpty ? when : (card['title'] ?? ''), style: const TextStyle(fontSize: 15)),
      ),
      body: InteractiveViewer(
        maxScale: 6,
        child: Center(
          child: Stack(
            alignment: Alignment.center,
            children: [
              Art(card['card'] as String?, fit: BoxFit.contain),
              Art('items/${card['id']}/photo/large.webp', fit: BoxFit.contain),
            ],
          ),
        ),
      ),
    );
  }
}
