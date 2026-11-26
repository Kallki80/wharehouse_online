import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:http/http.dart' as http;

import '../api_config.dart';

/// Admin › Merge Names
///
/// The same client / vendor / driver written two ways in a list. Every entry of the name you remove is
/// renamed to the name you keep - nothing is deleted - and the duplicate is removed from the list.
class MergeNamesPage extends StatefulWidget {
  final String initialKind;
  const MergeNamesPage({super.key, this.initialKind = 'client'});

  @override
  State<MergeNamesPage> createState() => _MergeNamesPageState();
}

class _MergeNamesPageState extends State<MergeNamesPage> {
  static const _kinds = [
    ['client', 'Clients'],
    ['bgrade_client', 'B grade clients'],
    ['vendor', 'Purchase vendors'],
    ['packaging_vendor', 'Packaging vendors'],
    ['driver', 'Drivers'],
    ['product_manager', 'Product managers'],
  ];

  late String _kind = widget.initialKind;
  bool _loading = true;
  String? _error;
  List<String> _names = [];
  String? _from;
  String? _to;
  Map<String, dynamic>? _preview;
  bool _previewing = false;
  bool _merging = false;
  final _password = TextEditingController();
  final List<String> _done = [];

  String get _kindLabel => _kinds.firstWhere((k) => k[0] == _kind, orElse: () => _kinds.first)[1];

  @override
  void initState() {
    super.initState();
    _loadNames();
  }

  @override
  void dispose() {
    _password.dispose();
    super.dispose();
  }

  Future<void> _loadNames() async {
    setState(() {
      _loading = true;
      _error = null;
    });
    try {
      final res = await http.get(Uri.parse('$baseUrl/merge_names/list').replace(queryParameters: {'kind': _kind}));
      if (res.statusCode == 404) throw Exception('The server is older - install the new server file first');
      if (res.statusCode != 200) throw Exception('Server error ${res.statusCode}');
      final b = jsonDecode(res.body) as Map;
      if (!mounted) return;
      setState(() {
        _names = List<String>.from(((b['names'] as List?) ?? []).map((e) => '$e'));
        _loading = false;
      });
    } catch (e) {
      if (!mounted) return;
      setState(() {
        _error = e.toString().replaceFirst('Exception: ', '');
        _loading = false;
      });
    }
  }

  void _setKind(String k) {
    if (k == _kind || _merging) return;
    setState(() {
      _kind = k;
      _from = null;
      _to = null;
      _preview = null;
    });
    _loadNames();
  }

  Future<void> _pick(bool isFrom) async {
    final exclude = isFrom ? _to : _from;
    final chosen = await showModalBottomSheet<String>(
      context: context,
      isScrollControlled: true,
      builder: (_) => _NamePickerSheet(
        title: isFrom ? 'Name to remove (duplicate)' : 'Name to keep',
        names: _names.where((i) => i != exclude).toList(),
      ),
    );
    if (chosen == null) return;
    setState(() {
      if (isFrom) {
        _from = chosen;
      } else {
        _to = chosen;
      }
      _preview = null;
    });
    _loadPreview();
  }

  Future<void> _loadPreview() async {
    if (_from == null || _to == null) return;
    setState(() => _previewing = true);
    try {
      final res = await http.post(
        Uri.parse('$baseUrl/merge_names'),
        headers: {'Content-Type': 'application/json'},
        body: jsonEncode({'kind': _kind, 'from_name': _from, 'to_name': _to, 'preview': true}),
      );
      final b = jsonDecode(res.body) as Map;
      if (!mounted) return;
      if (res.statusCode == 200 && b['success'] == true) {
        setState(() => _preview = Map<String, dynamic>.from(b));
      } else {
        _snack(b['message']?.toString() ?? 'Could not check', Colors.red);
      }
    } catch (e) {
      _snack('Could not check: $e', Colors.red);
    } finally {
      if (mounted) setState(() => _previewing = false);
    }
  }

  Future<void> _merge() async {
    if (_from == null || _to == null) return;
    if (_password.text.isEmpty) {
      _snack('Enter the admin password', Colors.orange);
      return;
    }
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('Merge names?'),
        content: Text(
          "All entries of '$_from' will be changed to '$_to', and '$_from' will be removed from the list.\n\n"
          'No entries are deleted. This cannot be undone from the app.',
        ),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('CANCEL')),
          TextButton(onPressed: () => Navigator.pop(ctx, true), child: const Text('MERGE')),
        ],
      ),
    );
    if (ok != true) return;
    setState(() => _merging = true);
    try {
      final res = await http
          .post(
            Uri.parse('$baseUrl/merge_names'),
            headers: {'Content-Type': 'application/json'},
            body: jsonEncode({'kind': _kind, 'from_name': _from, 'to_name': _to, 'admin_key': _password.text}),
          )
          .timeout(const Duration(minutes: 2));
      final b = jsonDecode(res.body) as Map;
      if (res.statusCode == 200 && b['success'] == true) {
        final renamed = Map<String, dynamic>.from((b['renamed_rows'] as Map?) ?? {});
        final total = renamed.values.fold<num>(0, (s, v) => s + (v as num));
        _done.insert(0, "$_kindLabel: '${b['from_name']}' → '${b['to_name']}' · $total entries changed");
        _snack(b['message']?.toString() ?? 'Merged', Colors.green);
        setState(() {
          _from = null;
          _preview = null;
        });
        await _loadNames();
      } else {
        _snack(b['message']?.toString() ?? 'Merge failed', Colors.red);
      }
    } catch (e) {
      _snack('Merge failed: $e', Colors.red);
    } finally {
      if (mounted) setState(() => _merging = false);
    }
  }

  void _snack(String t, Color c) {
    if (!mounted) return;
    ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(t), backgroundColor: c));
  }

  Widget _pickerTile(String label, String? value, bool isFrom, Color color) {
    return Card(
      margin: const EdgeInsets.symmetric(vertical: 6),
      child: ListTile(
        leading: Icon(isFrom ? Icons.remove_circle_outline : Icons.check_circle_outline, color: color),
        title: Text(label, style: TextStyle(fontSize: 12, color: Colors.grey.shade700)),
        subtitle: Text(
          value ?? 'Tap to choose',
          style: TextStyle(
            fontSize: 16,
            fontWeight: value == null ? FontWeight.normal : FontWeight.w700,
            color: value == null ? Colors.grey : null,
          ),
        ),
        trailing: const Icon(Icons.arrow_drop_down),
        onTap: _merging || _loading ? null : () => _pick(isFrom),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(
        title: const Text('Merge Names'),
        actions: [IconButton(icon: const Icon(Icons.refresh), onPressed: _loading ? null : _loadNames)],
      ),
      body: ListView(padding: const EdgeInsets.all(16), children: [
        Wrap(spacing: 6, runSpacing: 6, children: [
          for (final k in _kinds)
            ChoiceChip(label: Text(k[1]), selected: _kind == k[0], onSelected: (_) => _setKind(k[0])),
        ]),
        const SizedBox(height: 10),
        Text(
          'Use this when a list has the same $_kindLabel under two names (e.g. "Zomato Noida" and "ZOMATO NOIDA"). '
          'Every entry of the name you remove is changed to the name you keep - nothing is deleted - and the '
          'duplicate is removed from the list. Details of the list (location, km, vehicle, phone) move over where '
          'the kept name has none. For items use Merge Items.',
          style: TextStyle(fontSize: 13, color: Colors.grey.shade700),
        ),
        const SizedBox(height: 12),
        if (_loading)
          const Center(child: Padding(padding: EdgeInsets.all(16), child: CircularProgressIndicator()))
        else if (_error != null)
          Padding(padding: const EdgeInsets.all(12), child: Text('Could not load the list: $_error', style: const TextStyle(color: Colors.red)))
        else ...[
          _pickerTile('Name to remove (duplicate / wrong spelling)', _from, true, Colors.red.shade400),
          const Center(child: Icon(Icons.arrow_downward)),
          _pickerTile('Name to keep', _to, false, Colors.green.shade600),
          const SizedBox(height: 8),
          if (_previewing) const Center(child: Padding(padding: EdgeInsets.all(12), child: CircularProgressIndicator())),
          if (_preview != null) _previewCard(),
          if (_preview != null) ...[
            const SizedBox(height: 12),
            TextField(
              controller: _password,
              obscureText: true,
              decoration: const InputDecoration(labelText: 'Admin password', border: OutlineInputBorder()),
            ),
            const SizedBox(height: 12),
            ElevatedButton.icon(
              style: ElevatedButton.styleFrom(backgroundColor: Colors.indigo, foregroundColor: Colors.white),
              icon: _merging
                  ? const SizedBox(width: 18, height: 18, child: CircularProgressIndicator(strokeWidth: 2, color: Colors.white))
                  : const Icon(Icons.merge_type),
              label: Text(_merging ? 'Merging...' : "Merge '$_from' into '$_to'"),
              onPressed: _merging ? null : _merge,
            ),
          ],
        ],
        if (_done.isNotEmpty) ...[
          const SizedBox(height: 24),
          const Text('Merged in this session', style: TextStyle(fontWeight: FontWeight.w700)),
          for (final d in _done)
            Padding(padding: const EdgeInsets.symmetric(vertical: 2), child: Text(d, style: const TextStyle(fontSize: 13))),
        ],
      ]),
    );
  }

  Widget _previewCard() {
    final p = _preview!;
    final details = List<Map<String, dynamic>>.from(((p['details'] as List?) ?? []).map((e) => Map<String, dynamic>.from(e as Map)));
    final warnings = List<String>.from((p['warnings'] as List?) ?? []);
    return Card(
      color: Colors.indigo.shade50,
      child: Padding(
        padding: const EdgeInsets.all(12),
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Text(
            details.isEmpty
                ? "'${p['from_name']}' has no entries. It will just be removed from the list."
                : "${p['total_rows']} entries of '${p['from_name']}' will change to '${p['to_name']}':",
            style: const TextStyle(fontWeight: FontWeight.w600),
          ),
          const SizedBox(height: 6),
          for (final d in details)
            Padding(
              padding: const EdgeInsets.symmetric(vertical: 1),
              child: Row(children: [
                Expanded(child: Text(d['label'].toString(), style: const TextStyle(fontSize: 13))),
                Text('${d['rows']}', style: const TextStyle(fontSize: 13, fontWeight: FontWeight.w600)),
              ]),
            ),
          for (final w in warnings)
            Container(
              margin: const EdgeInsets.only(top: 8),
              padding: const EdgeInsets.all(8),
              decoration: BoxDecoration(color: Colors.orange.shade50, borderRadius: BorderRadius.circular(8)),
              child: Text(w, style: TextStyle(fontSize: 12, color: Colors.orange.shade900)),
            ),
        ]),
      ),
    );
  }
}

/// Bottom sheet with a search box and the names of the list.
class _NamePickerSheet extends StatefulWidget {
  final String title;
  final List<String> names;
  const _NamePickerSheet({required this.title, required this.names});

  @override
  State<_NamePickerSheet> createState() => _NamePickerSheetState();
}

class _NamePickerSheetState extends State<_NamePickerSheet> {
  String _q = '';

  @override
  Widget build(BuildContext context) {
    final q = _q.trim().toLowerCase();
    final list = q.isEmpty ? widget.names : widget.names.where((i) => i.toLowerCase().contains(q)).toList();
    return SafeArea(
      child: Padding(
        padding: EdgeInsets.only(bottom: MediaQuery.of(context).viewInsets.bottom),
        child: SizedBox(
          height: MediaQuery.of(context).size.height * 0.75,
          child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
            Padding(
              padding: const EdgeInsets.fromLTRB(16, 16, 16, 8),
              child: Text(widget.title, style: const TextStyle(fontSize: 16, fontWeight: FontWeight.w700)),
            ),
            Padding(
              padding: const EdgeInsets.symmetric(horizontal: 16),
              child: TextField(
                autofocus: true,
                decoration: const InputDecoration(prefixIcon: Icon(Icons.search), hintText: 'Search name'),
                onChanged: (v) => setState(() => _q = v),
              ),
            ),
            const SizedBox(height: 8),
            Expanded(
              child: list.isEmpty
                  ? const Center(child: Text('No matching name'))
                  : ListView.builder(
                      itemCount: list.length,
                      itemBuilder: (_, i) => ListTile(
                        dense: true,
                        title: Text(list[i]),
                        onTap: () => Navigator.pop(context, list[i]),
                      ),
                    ),
            ),
          ]),
        ),
      ),
    );
  }
}
