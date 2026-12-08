import 'package:flutter/material.dart';
import 'package:url_launcher/url_launcher.dart';

import '../api.dart';
import '../ui.dart';

class AccountScreen extends StatelessWidget {
  const AccountScreen({super.key});

  @override
  Widget build(BuildContext context) {
    final me = Api.i.me ?? {};
    return Scaffold(
      appBar: AppBar(
        title: const Text('Account', style: TextStyle(fontWeight: FontWeight.w800, letterSpacing: -.5)),
      ),
      body: ListView(
        padding: const EdgeInsets.all(16),
        children: [
          Row(
            children: [
              CircleAvatar(
                radius: 28,
                backgroundColor: C.red,
                child: Text(
                  ((me['name'] as String?)?.trim().isNotEmpty == true ? me['name'] as String : '?')
                      .substring(0, 1)
                      .toUpperCase(),
                  style: const TextStyle(fontSize: 22, fontWeight: FontWeight.w800, color: Colors.white),
                ),
              ),
              const SizedBox(width: 14),
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text('${me['name'] ?? ''}', style: Theme.of(context).textTheme.titleLarge),
                    Text('${me['email'] ?? ''}', style: const TextStyle(color: C.muted)),
                  ],
                ),
              ),
              if (me['role'] != null)
                Badge2('${me['role']}'.toUpperCase(), color: me['role'] == 'member' ? C.panel2 : C.redDeep),
            ],
          ),
          const SizedBox(height: 24),
          _Tile(icon: Icons.dns_outlined, title: 'Server', sub: Api.i.server),
          _Tile(
            icon: Icons.open_in_browser_rounded,
            title: 'Open Surflex in the browser',
            sub: 'Passwords, two-step sign-in, devices, uploads and server settings',
            onTap: () => launchUrl(Uri.parse(Api.i.server), mode: LaunchMode.externalApplication),
          ),
          const SizedBox(height: 16),
          OutlinedButton.icon(
            style: OutlinedButton.styleFrom(foregroundColor: const Color(0xFFFF8A7E)),
            onPressed: () async {
              final ok = await showDialog<bool>(
                context: context,
                builder: (c) => AlertDialog(
                  backgroundColor: C.panel2,
                  title: const Text('Sign out?'),
                  content: const Text('This device stops being signed in to your Surflex account.'),
                  actions: [
                    TextButton(onPressed: () => Navigator.pop(c, false), child: const Text('Cancel')),
                    TextButton(
                      onPressed: () => Navigator.pop(c, true),
                      child: const Text('Sign out', style: TextStyle(color: C.red)),
                    ),
                  ],
                ),
              );
              if (ok == true) await Api.i.signOut();
            },
            icon: const Icon(Icons.logout_rounded),
            label: const Text('Sign out'),
          ),
          const SizedBox(height: 28),
          const Center(
            child: Text('Surflex for mobile 0.1.0', style: TextStyle(color: C.muted, fontSize: 12)),
          ),
        ],
      ),
    );
  }
}

class _Tile extends StatelessWidget {
  const _Tile({required this.icon, required this.title, this.sub, this.onTap});
  final IconData icon;
  final String title;
  final String? sub;
  final VoidCallback? onTap;

  @override
  Widget build(BuildContext context) {
    return Container(
      margin: const EdgeInsets.only(bottom: 8),
      decoration: BoxDecoration(
        color: C.panel,
        borderRadius: BorderRadius.circular(6),
        border: Border.all(color: C.line),
      ),
      child: ListTile(
        onTap: onTap,
        leading: Icon(icon, color: C.soft),
        title: Text(title, style: const TextStyle(fontWeight: FontWeight.w600)),
        subtitle: sub == null ? null : Text(sub!, style: const TextStyle(color: C.muted, fontSize: 12.5)),
        trailing: onTap == null ? null : const Icon(Icons.chevron_right_rounded, color: C.muted),
      ),
    );
  }
}
