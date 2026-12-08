// First screen: the server's address, then email and password (and the 6-digit code when the account
// has two-step sign-in).

import 'package:flutter/material.dart';
import 'package:shared_preferences/shared_preferences.dart';

import '../api.dart';
import '../ui.dart';

class ConnectScreen extends StatefulWidget {
  const ConnectScreen({super.key});

  @override
  State<ConnectScreen> createState() => _ConnectScreenState();
}

class _ConnectScreenState extends State<ConnectScreen> {
  final _server = TextEditingController();
  final _email = TextEditingController();
  final _password = TextEditingController();
  final _code = TextEditingController();
  String? _base; // set once the address checks out
  bool _needCode = false;
  bool _busy = false;
  String? _error;

  @override
  void initState() {
    super.initState();
    SharedPreferences.getInstance().then((p) {
      _server.text = p.getString('server') ?? '';
      _email.text = p.getString('email') ?? '';
    });
  }

  Future<void> _check() async {
    final base = Api.normalise(_server.text);
    if (base.isEmpty) return setState(() => _error = 'Type the address of your Surflex server.');
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      final state = await Api.i.probe(base);
      if (state['setup'] == true) {
        setState(
          () => _error = 'This server has no accounts yet. Open it in a browser once to make the owner account.',
        );
      } else {
        setState(() => _base = base);
      }
    } catch (e) {
      setState(() => _error = e.toString());
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _signIn() async {
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      await Api.i.signIn(_base!, _email.text.trim(), _password.text, code: _needCode ? _code.text.trim() : null);
      final p = await SharedPreferences.getInstance();
      await p.setString('email', _email.text.trim());
    } on ApiError catch (e) {
      setState(() {
        if (e.code == 'totp_required') {
          if (_needCode) _error = e.message;
          _needCode = true;
        } else {
          _error = e.message;
        }
      });
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final step2 = _base != null;
    return Scaffold(
      body: SafeArea(
        child: Center(
          child: SingleChildScrollView(
            padding: const EdgeInsets.all(28),
            child: ConstrainedBox(
              constraints: const BoxConstraints(maxWidth: 420),
              child: AnimatedSize(
                duration: const Duration(milliseconds: 380),
                curve: ease,
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    const Align(alignment: Alignment.centerLeft, child: Logo(size: 46)),
                    const SizedBox(height: 28),
                    Text(
                      step2 ? 'Sign in' : 'Your own streaming service',
                      style: Theme.of(context).textTheme.headlineMedium,
                    ),
                    const SizedBox(height: 8),
                    Text(
                      step2
                          ? 'Use the email and password of your Surflex account on ${Uri.parse(_base!).host}.'
                          : 'Type the address of your Surflex server, the same one you open in the browser.',
                      style: const TextStyle(color: C.soft, height: 1.45),
                    ),
                    const SizedBox(height: 24),
                    if (!step2) ...[
                      TextField(
                        controller: _server,
                        keyboardType: TextInputType.url,
                        autocorrect: false,
                        textInputAction: TextInputAction.go,
                        onSubmitted: (_) => _check(),
                        decoration: const InputDecoration(
                          labelText: 'Server address',
                          hintText: 'http://100.x.y.z:8830',
                        ),
                      ),
                    ] else ...[
                      TextField(
                        controller: _email,
                        keyboardType: TextInputType.emailAddress,
                        autocorrect: false,
                        autofillHints: const [AutofillHints.email],
                        textInputAction: TextInputAction.next,
                        decoration: const InputDecoration(labelText: 'Email'),
                      ),
                      const SizedBox(height: 12),
                      TextField(
                        controller: _password,
                        obscureText: true,
                        autofillHints: const [AutofillHints.password],
                        textInputAction: _needCode ? TextInputAction.next : TextInputAction.go,
                        onSubmitted: (_) => _needCode ? null : _signIn(),
                        decoration: const InputDecoration(labelText: 'Password'),
                      ),
                      if (_needCode) ...[
                        const SizedBox(height: 12),
                        TextField(
                          controller: _code,
                          autofocus: true,
                          keyboardType: TextInputType.visiblePassword,
                          autofillHints: const [AutofillHints.oneTimeCode],
                          textInputAction: TextInputAction.go,
                          onSubmitted: (_) => _signIn(),
                          decoration: const InputDecoration(
                            labelText: 'Two-step code',
                            hintText: '6-digit code or a recovery code',
                          ),
                        ),
                      ],
                    ],
                    if (_error != null) ...[
                      const SizedBox(height: 14),
                      Text(_error!, style: const TextStyle(color: Color(0xFFFF8A7E), height: 1.4)),
                    ],
                    const SizedBox(height: 20),
                    FilledButton(
                      onPressed: _busy ? null : (step2 ? _signIn : _check),
                      child: _busy
                          ? const SizedBox(
                              width: 20,
                              height: 20,
                              child: CircularProgressIndicator(strokeWidth: 2, color: Colors.white),
                            )
                          : Text(step2 ? 'Sign in' : 'Continue'),
                    ),
                    if (step2)
                      TextButton(
                        onPressed: _busy
                            ? null
                            : () => setState(() {
                                _base = null;
                                _needCode = false;
                                _error = null;
                              }),
                        child: const Text('Use another server', style: TextStyle(color: C.muted)),
                      ),
                    if (!step2) ...[
                      const SizedBox(height: 18),
                      const Text(
                        'No account? Ask the server\'s owner for an invite link and open it in the browser first.',
                        style: TextStyle(color: C.muted, fontSize: 12.5, height: 1.45),
                      ),
                    ],
                  ],
                ),
              ),
            ),
          ),
        ),
      ),
    );
  }
}
