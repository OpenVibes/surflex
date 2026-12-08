import 'package:flutter/material.dart';

import 'api.dart';
import 'screens/photo.dart';
import 'screens/player.dart';
import 'screens/show.dart';
import 'screens/title.dart';

void openCard(BuildContext context, Json card) {
  final kind = card['kind'];
  final Widget page;
  if (kind == 'show' && card['show'] != null) {
    page = ShowScreen(showKey: card['show'] as String, preview: card);
  } else if (kind == 'photo') {
    page = PhotoScreen(card: card);
  } else {
    page = TitleScreen(id: card['id'] as String, preview: card);
  }
  Navigator.of(context).push(MaterialPageRoute(builder: (_) => page));
}

Future<void> play(BuildContext context, String id, {double? at}) {
  return Navigator.of(context, rootNavigator: true).push(
    PageRouteBuilder(
      opaque: true,
      transitionDuration: const Duration(milliseconds: 260),
      pageBuilder: (_, _, _) => PlayerScreen(id: id, startAt: at),
      transitionsBuilder: (_, a, _, child) => FadeTransition(opacity: a, child: child),
    ),
  );
}
