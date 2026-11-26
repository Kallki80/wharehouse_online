import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:http/http.dart' as http;

import '../api_config.dart';

/// GPM: packaging material cost per kg (or per piece for items counted in pieces), asked before the
/// item-wise GPM. Saved for each item and filled in next time - change it only when it changes.
/// Packaging cost of an item = this cost x quantity dispatched in Sales entries of the period.
/// Returns true on OK (values saved), null when cancelled.
class GpmPackagingCostPage extends StatefulWidget {
  final Map<String, String> query; // start, end
  const GpmPackagingCostPage({super.key, required this.query});

  static Future<bool?> confirm(BuildContext context, Map<String, String> query) {
    return Navigator.push<bool>(context, MaterialPageRoute(builder: (_) => GpmPackagingCostPage(query: query)));
  }

  @override
  State<GpmPackagingCostPage> createState() => _GpmPackagingCostPageState();
}

class _GpmPackagingCostPageState extends State<GpmPackagingCostPage> {
  bool _loading = true;
  bool _saving = false;
  String? _error;
  List<Map<String, dynamic>> _items = [];
  final Map<String, TextEditingController> _c = {};
  String _search = '';

  @override
  void initState() {
    super.initState();
    _load();
  }

  @override
  void dispose() {
    for (final c in _c.values) {
      c.dispose();
    }
    super.dispose();
  }

  String _n(dynamic v) {
    final x = v is num ? v.toDouble() : double.tryParse('${v ?? ''}');
    if (x == null) return '';
    return x == x.roundToDouble() ? x.toStringAsFixed(0) : x.toStringAsFixed(4).replaceFirst(RegExp(r'0+$'), '');
  }

  Future<void> _load() async {
    try {
      final res = await http.get(Uri.parse('$baseUrl/gpm/packaging_costs')
          .replace(queryParameters: {'start': widget.query['start'] ?? '', 'end': widget.query['end'] ?? ''}));
      if (res.statusCode == 404) {
        // older server: nothing to ask
        if (mounted) Navigator.pop(context, true);
        return;
      }
      if (res.statusCode != 200) throw Exception('Server error ${res.statusCode}');
      final b = jsonDecode(res.body) as Map;
      final items = ((b['items'] as List?) ?? []).map((e) => Map<String, dynamic>.from(e as Map)).toList();
      for (final i in items) {
        _c['${i['item']}'] = TextEditingController(text: _n(i['cost']));
      }
      if (!mounted) return;
      if (items.isEmpty) {
        Navigator.pop(context, true);
        return;
      }
      setState(() => _items = items);
    } catch (e) {
      if (mounted) setState(() => _error = '$e');
    } finally {
      if (mounted) setState(() => _loading = false);
    }
  }

  Future<void> _ok() async {
    final missing = _items.where((i) {
      final t = _c['${i['item']}']!.text.trim();
      return t.isEmpty || double.tryParse(t) == null || double.parse(t) < 0;
    }).map((i) => '${i['item']}').toList();
    if (missing.isNotEmpty) {
      ScaffoldMessenger.of(context).showSnackBar(SnackBar(
        content: Text('Enter the packaging cost (0 if none) for: ${missing.join(', ')}'),
        backgroundColor: Colors.red,
      ));
      return;
    }
    final changed = <Map<String, dynamic>>[];
    for (final i in _items) {
      final v = double.parse(_c['${i['item']}']!.text.trim());
      final old = (i['cost'] as num?)?.toDouble();
      if (old == null || (old - v).abs() > 1e-9) changed.add({'item': i['item'], 'cost': v});
    }
    setState(() => _saving = true);
    try {
      if (changed.isNotEmpty) {
        final res = await http.post(Uri.parse('$baseUrl/gpm/packaging_costs'),
            headers: {'Content-Type': 'application/json'}, body: jsonEncode({'rows': changed}));
        if (res.statusCode != 200) throw Exception('Server error ${res.statusCode}');
      }
      if (mounted) Navigator.pop(context, true);
    } catch (e) {
      if (mounted) ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text('Not saved: $e'), backgroundColor: Colors.red));
    } finally {
      if (mounted) setState(() => _saving = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final shown = _items.where((i) => _search.isEmpty || '${i['item']}'.toLowerCase().contains(_search)).toList()
      ..sort((a, b) => (a['cost'] == null ? 0 : 1).compareTo(b['cost'] == null ? 0 : 1));
    final missing = _items.where((i) => i['cost'] == null).length;
    return Scaffold(
      appBar: AppBar(title: const Text('Packaging cost per kg / piece')),
      bottomNavigationBar: _items.isEmpty
          ? null
          : SafeArea(
              child: Padding(
                padding: const EdgeInsets.fromLTRB(12, 6, 12, 10),
                child: Row(children: [
                  Expanded(
                    child: OutlinedButton(
                      style: OutlinedButton.styleFrom(minimumSize: const Size(64, 48)),
                      onPressed: _saving ? null : () => Navigator.pop(context),
                      child: const Text('CANCEL'),
                    ),
                  ),
                  const SizedBox(width: 10),
                  Expanded(
                    flex: 2,
                    child: ElevatedButton(
                      style: ElevatedButton.styleFrom(minimumSize: const Size(64, 48)),
                      onPressed: _saving ? null : _ok,
                      child: Text(_saving ? 'Saving...' : 'OK - CALCULATE GPM'),
                    ),
                  ),
                ]),
              ),
            ),
      body: _loading
          ? const Center(child: CircularProgressIndicator())
          : _error != null
              ? Center(child: Padding(padding: const EdgeInsets.all(16), child: Text(_error!, style: const TextStyle(color: Colors.red))))
              : ListView(padding: const EdgeInsets.fromLTRB(12, 12, 12, 24), children: [
                  Card(
                    color: Colors.indigo.shade50,
                    child: const Padding(
                      padding: EdgeInsets.all(12),
                      child: Text(
                        'Packaging material cost for each kg (or each piece, for items counted in pieces) sent out. '
                        'GPM after FMD and packaging = GPM after FMD − this cost × quantity dispatched in Sales entries of the period.\n'
                        'Saved values are filled in - change them only if the cost changed. Enter 0 for items without packaging.',
                        style: TextStyle(fontSize: 12),
                      ),
                    ),
                  ),
                  if (missing > 0)
                    Padding(
                      padding: const EdgeInsets.symmetric(vertical: 6),
                      child: Text('$missing item(s) have no packaging cost yet', style: TextStyle(color: Colors.red.shade700, fontWeight: FontWeight.w700)),
                    ),
                  TextField(
                    decoration: const InputDecoration(prefixIcon: Icon(Icons.search), hintText: 'Search item', isDense: true),
                    onChanged: (v) => setState(() => _search = v.trim().toLowerCase()),
                  ),
                  const SizedBox(height: 6),
                  for (final i in shown)
                    Card(
                      key: ValueKey('pkc-${i['item']}'),
                      margin: const EdgeInsets.symmetric(vertical: 4),
                      shape: i['cost'] == null
                          ? RoundedRectangleBorder(side: BorderSide(color: Colors.red.shade300), borderRadius: BorderRadius.circular(12))
                          : null,
                      child: Padding(
                        padding: const EdgeInsets.fromLTRB(12, 8, 12, 8),
                        child: Row(children: [
                          Expanded(
                            child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                              Text('${i['item']}', style: const TextStyle(fontWeight: FontWeight.w700)),
                              Text(i['cost'] == null ? 'not entered yet' : 'saved ${('${i['updated_at'] ?? ''}').split('T').first}',
                                  style: TextStyle(fontSize: 11, color: i['cost'] == null ? Colors.red.shade700 : Colors.grey.shade700)),
                            ]),
                          ),
                          SizedBox(
                            width: 140,
                            child: TextField(
                              controller: _c['${i['item']}'],
                              keyboardType: const TextInputType.numberWithOptions(decimal: true),
                              decoration: InputDecoration(labelText: '₹ per ${i['unit']}', isDense: true),
                            ),
                          ),
                        ]),
                      ),
                    ),
                ]),
    );
  }
}
