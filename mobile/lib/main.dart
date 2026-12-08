import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import 'api.dart';
import 'nav.dart';
import 'screens/browse.dart';
import 'screens/connect.dart';
import 'screens/home.dart';
import 'screens/search.dart';
import 'ui.dart';

Future<void> main() async {
  WidgetsFlutterBinding.ensureInitialized();
  SystemChrome.setSystemUIOverlayStyle(
    const SystemUiOverlayStyle(
      statusBarColor: Colors.transparent,
      statusBarIconBrightness: Brightness.light,
      systemNavigationBarColor: C.bg,
    ),
  );
  SystemChrome.setPreferredOrientations([DeviceOrientation.portraitUp]);
  await Api.i.load();
  if (_testServer.isNotEmpty && !Api.i.signedIn) {
    await Api.i.signIn(Api.normalise(_testServer), _testEmail, _testPassword);
  }
  if (_testOpen.startsWith('search:')) SearchScreen.testQuery = _testOpen.substring(7);
  runApp(const SurflexApp());
}

// Layout checks only, against a throwaway test server: build with
//   --dart-define=SURFLEX_TEST_SERVER=… --dart-define=SURFLEX_TEST_EMAIL=… --dart-define=SURFLEX_TEST_PASSWORD=…
// and optionally SURFLEX_TEST_OPEN=title:<id> | show:<key> | play:<id> | search:<words> | tab:<0-3>.
const _testServer = String.fromEnvironment('SURFLEX_TEST_SERVER');
const _testEmail = String.fromEnvironment('SURFLEX_TEST_EMAIL');
const _testPassword = String.fromEnvironment('SURFLEX_TEST_PASSWORD');
const _testOpen = String.fromEnvironment('SURFLEX_TEST_OPEN');

class SurflexApp extends StatelessWidget {
  const SurflexApp({super.key});

  @override
  Widget build(BuildContext context) {
    return MaterialApp(
      title: 'Surflex',
      debugShowCheckedModeBanner: false,
      theme: surflexTheme(),
      home: ListenableBuilder(
        listenable: Api.i,
        builder: (_, _) => AnimatedSwitcher(
          duration: const Duration(milliseconds: 350),
          child: Api.i.signedIn ? const Shell(key: ValueKey('shell')) : const ConnectScreen(key: ValueKey('connect')),
        ),
      ),
    );
  }
}

class Shell extends StatefulWidget {
  const Shell({super.key});

  @override
  State<Shell> createState() => _ShellState();
}

class _ShellState extends State<Shell> {
  int _tab = 0;
  final _keys = List.generate(4, (_) => GlobalKey<NavigatorState>());

  @override
  void initState() {
    super.initState();
    if (_testOpen.isNotEmpty) {
      WidgetsBinding.instance.addPostFrameCallback((_) => Future.delayed(const Duration(milliseconds: 600), _openTest));
    }
  }

  void _openTest() {
    final i = _testOpen.indexOf(':');
    final what = _testOpen.substring(0, i), arg = _testOpen.substring(i + 1);
    if (what == 'tab') return setState(() => _tab = int.parse(arg));
    if (what == 'search') {
      return setState(() => _tab = 2);
    }
    final ctx = _keys[0].currentContext!;
    if (what == 'play') {
      play(ctx, arg);
    } else {
      openCard(ctx, what == 'show' ? {'kind': 'show', 'show': arg, 'id': arg} : {'kind': 'movie', 'id': arg});
    }
  }

  static const _pages = <Widget>[HomeScreen(), BrowseScreen(), SearchScreen(), MyListScreen()];

  @override
  Widget build(BuildContext context) {
    return PopScope(
      canPop: false,
      onPopInvokedWithResult: (didPop, _) {
        if (didPop) return;
        final nav = _keys[_tab].currentState;
        if (nav != null && nav.canPop()) {
          nav.pop();
        } else if (_tab != 0) {
          setState(() => _tab = 0);
        } else {
          SystemNavigator.pop();
        }
      },
      child: Scaffold(
        body: IndexedStack(
          index: _tab,
          children: [
            for (var i = 0; i < _pages.length; i++)
              Navigator(
                key: _keys[i],
                onGenerateRoute: (_) => MaterialPageRoute(builder: (_) => _pages[i]),
              ),
          ],
        ),
        bottomNavigationBar: NavigationBarTheme(
          data: NavigationBarThemeData(
            backgroundColor: C.bg2,
            indicatorColor: C.red.withValues(alpha: .16),
            surfaceTintColor: Colors.transparent,
            height: 64,
            labelTextStyle: WidgetStateProperty.resolveWith(
              (s) => TextStyle(
                fontSize: 11.5,
                fontWeight: FontWeight.w600,
                color: s.contains(WidgetState.selected) ? C.ink : C.muted,
              ),
            ),
            iconTheme: WidgetStateProperty.resolveWith(
              (s) => IconThemeData(color: s.contains(WidgetState.selected) ? C.red : C.muted),
            ),
          ),
          child: NavigationBar(
            selectedIndex: _tab,
            labelBehavior: NavigationDestinationLabelBehavior.alwaysShow,
            onDestinationSelected: (i) {
              if (i == _tab) {
                _keys[i].currentState?.popUntil((r) => r.isFirst);
              } else {
                setState(() => _tab = i);
              }
            },
            destinations: const [
              NavigationDestination(
                icon: Icon(Icons.home_outlined),
                selectedIcon: Icon(Icons.home_rounded),
                label: 'Home',
              ),
              NavigationDestination(
                icon: Icon(Icons.video_library_outlined),
                selectedIcon: Icon(Icons.video_library_rounded),
                label: 'Browse',
              ),
              NavigationDestination(icon: Icon(Icons.search_rounded), label: 'Search'),
              NavigationDestination(
                icon: Icon(Icons.bookmark_border_rounded),
                selectedIcon: Icon(Icons.bookmark_rounded),
                label: 'My list',
              ),
            ],
          ),
        ),
      ),
    );
  }
}
