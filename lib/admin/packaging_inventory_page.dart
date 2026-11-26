import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:http/http.dart' as http;
import 'package:intl/intl.dart';

import '../api_config.dart';
import '../utils/file_saver.dart';

/// Admin › Packaging Material Inventory
///
/// Control date wise, per packaging item:
///   opening     = Packaging Stock entered on the date
///   received    = Packaging Material Entry (accepted) with that control date
///   closing     = Packaging Stock entered on the next date
///   consumption = opening + received − closing
/// Stock entries can be corrected, deleted or added here (Admin password).
class PackagingInventoryPage extends StatefulWidget {
  const PackagingInventoryPage({super.key});

  @override
  State<PackagingInventoryPage> createState() => _PackagingInventoryPageState();
}

class _PackagingInventoryPageState extends State<PackagingInventoryPage> {
  final _df = DateFormat('yyyy-MM-dd');
  final _show = DateFormat('dd-MM-yy');
  final _money = NumberFormat.currency(locale: 'en_IN', symbol: '₹', decimalDigits: 0);
  late DateTime _end = DateTime.now();
  late DateTime _start = DateTime.now().subtract(const Duration(days: 6));
  String? _item;
  bool _loading = false;
  String? _error;
  Map<String, dynamic>? _d;
  String? _adminKey; // remembered for this page after it worked once

  @override
  void initState() {
    super.initState();
    _load();
  }

  String _q(dynamic v) {
    if (v == null) return '—';
    final n = v is num ? v : double.tryParse('$v');
    if (n == null) return '$v';
    return n == n.roundToDouble() ? n.toStringAsFixed(0) : n.toStringAsFixed(2);
  }

  String _m(dynamic v) => v == null ? '—' : _money.format(v is num ? v : (double.tryParse('$v') ?? 0));
  String _dd(dynamic iso) {
    final d = DateTime.tryParse('${iso ?? ''}');
    return d == null ? '${iso ?? '—'}' : _show.format(d);
  }

  Future<void> _load() async {
    setState(() {
      _loading = true;
      _error = null;
    });
    try {
      final res = await http.get(Uri.parse('$baseUrl/packaging_inventory').replace(queryParameters: {
        'start': _df.format(_start),
        'end': _df.format(_end),
        if (_item != null) 'item': _item!,
      }));
      if (res.statusCode == 404) throw Exception('The server is older - install the new server file first');
      if (res.statusCode != 200) throw Exception('Server error ${res.statusCode}');
      final b = Map<String, dynamic>.from(jsonDecode(res.body) as Map);
      if (mounted) setState(() => _d = b);
    } catch (e) {
      if (mounted) setState(() => _error = '$e'.replaceFirst('Exception: ', ''));
    } finally {
      if (mounted) setState(() => _loading = false);
    }
  }

  Future<void> _pickDate(bool isStart) async {
    final picked = await showDatePicker(
      context: context,
      initialDate: isStart ? _start : _end,
      firstDate: DateTime(2024),
      lastDate: DateTime.now().add(const Duration(days: 1)),
    );
    if (picked == null) return;
    setState(() {
      if (isStart) {
        _start = picked;
        if (_end.isBefore(_start)) _end = _start;
      } else {
        _end = picked;
        if (_start.isAfter(_end)) _start = _end;
      }
    });
    _load();
  }

  Future<void> _download() async {
    try {
      final res = await http.get(Uri.parse('$baseUrl/packaging_inventory/export').replace(queryParameters: {
        'start': _df.format(_start),
        'end': _df.format(_end),
        if (_item != null) 'item': _item!,
      }));
      if (res.statusCode != 200) throw Exception('Server error ${res.statusCode}');
      if (!mounted) return;
      await saveOrShareFile(context,
          bytes: res.bodyBytes,
          fileName: 'Packaging_Inventory_${_df.format(_start)}_to_${_df.format(_end)}.xlsx',
          note: 'Packaging material inventory');
    } catch (e) {
      _snack('Download failed: $e', Colors.red);
    }
  }

  void _snack(String t, Color c) {
    if (!mounted) return;
    ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(t), backgroundColor: c));
  }

  Future<String?> _askPassword() async {
    if (_adminKey != null) return _adminKey;
    final ctrl = TextEditingController();
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('Admin password'),
        content: TextField(controller: ctrl, obscureText: true, autofocus: true, decoration: const InputDecoration(labelText: 'Password')),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('CANCEL')),
          TextButton(onPressed: () => Navigator.pop(ctx, true), child: const Text('OK')),
        ],
      ),
    );
    final v = ctrl.text;
    return ok == true && v.isNotEmpty ? v : null;
  }

  /// Edit (entry != null) or add (entry == null) a stock entry of [item] on [date].
  Future<void> _editEntry({required String item, required String date, required String unit, Map<String, dynamic>? entry}) async {
    final qty = TextEditingController(text: entry == null ? '' : _q(entry['qty']));
    final unitCtrl = TextEditingController(text: '${entry?['unit'] ?? unit}');
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: Text('${entry == null ? 'Add stock' : 'Correct stock'} · $item · ${_dd(date)}', style: const TextStyle(fontSize: 15)),
        content: Column(mainAxisSize: MainAxisSize.min, children: [
          TextField(
            controller: qty,
            autofocus: true,
            keyboardType: const TextInputType.numberWithOptions(decimal: true),
            decoration: const InputDecoration(labelText: 'Quantity in stock'),
          ),
          TextField(controller: unitCtrl, decoration: const InputDecoration(labelText: 'Unit')),
        ]),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('CANCEL')),
          TextButton(onPressed: () => Navigator.pop(ctx, true), child: const Text('SAVE')),
        ],
      ),
    );
    final q = double.tryParse(qty.text.trim());
    final u = unitCtrl.text.trim().isEmpty ? unit : unitCtrl.text.trim();
    if (ok != true) return;
    if (q == null || q < 0) {
      _snack('Enter a quantity', Colors.orange);
      return;
    }
    try {
      http.Response res;
      String? key;
      if (entry == null) {
        res = await http.post(Uri.parse('$baseUrl/packaging_stock'),
            headers: {'Content-Type': 'application/json'}, body: jsonEncode({'item': item, 'qty': q, 'unit': u, 'date': date}));
      } else {
        key = await _askPassword();
        if (key == null) return;
        res = await http.post(Uri.parse('$baseUrl/packaging_stock/update'),
            headers: {'Content-Type': 'application/json'}, body: jsonEncode({'id': entry['id'], 'qty': q, 'unit': u, 'admin_key': key}));
      }
      final b = jsonDecode(res.body) as Map;
      if (res.statusCode == 200 && b['success'] == true) {
        if (key != null) _adminKey = key;
        _snack('${b['message'] ?? 'Saved'}', Colors.green);
        await _load();
      } else {
        if (res.statusCode == 403) _adminKey = null;
        _snack('${b['message'] ?? 'Not saved'}', Colors.red);
      }
    } catch (e) {
      _snack('Not saved: $e', Colors.red);
    }
  }

  Future<void> _deleteEntry(Map<String, dynamic> entry, String item, String date) async {
    final sure = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: Text('Delete ${_q(entry['qty'])} ${entry['unit']} of $item on ${_dd(date)}?'),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('CANCEL')),
          TextButton(onPressed: () => Navigator.pop(ctx, true), child: const Text('DELETE', style: TextStyle(color: Colors.red))),
        ],
      ),
    );
    if (sure != true) return;
    final key = await _askPassword();
    if (key == null) return;
    try {
      final res = await http.delete(Uri.parse('$baseUrl/packaging_stock/${entry['id']}'), headers: {'X-Admin-Key': key});
      final b = jsonDecode(res.body) as Map;
      if (res.statusCode == 200 && b['success'] == true) {
        _adminKey = key;
        _snack('Deleted', Colors.green);
        await _load();
      } else {
        if (res.statusCode == 403) _adminKey = null;
        _snack('${b['message'] ?? 'Not deleted'}', Colors.red);
      }
    } catch (e) {
      _snack('Not deleted: $e', Colors.red);
    }
  }

  void _openRow(Map<String, dynamic> r) {
    final item = '${r['item']}';
    final unit = '${r['unit']}';
    showModalBottomSheet(
      context: context,
      isScrollControlled: true,
      builder: (ctx) {
        Widget entries(String title, String date, List list) => Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
              Row(children: [
                Expanded(child: Text('$title · ${_dd(date)}', style: const TextStyle(fontWeight: FontWeight.w700))),
                TextButton.icon(
                  icon: const Icon(Icons.add, size: 18),
                  label: const Text('Add'),
                  onPressed: () {
                    Navigator.pop(ctx);
                    _editEntry(item: item, date: date, unit: unit);
                  },
                ),
              ]),
              if (list.isEmpty) const Text('No stock entered', style: TextStyle(fontSize: 12, color: Colors.red)),
              for (final e in list.map((x) => Map<String, dynamic>.from(x as Map)))
                ListTile(
                  dense: true,
                  contentPadding: EdgeInsets.zero,
                  title: Text('${_q(e['qty'])} ${e['unit']}', style: const TextStyle(fontWeight: FontWeight.w600)),
                  subtitle: Text('entered ${e['time'] ?? ''}', style: const TextStyle(fontSize: 11)),
                  trailing: Row(mainAxisSize: MainAxisSize.min, children: [
                    IconButton(
                      icon: const Icon(Icons.edit_outlined, size: 20),
                      onPressed: () {
                        Navigator.pop(ctx);
                        _editEntry(item: item, date: date, unit: unit, entry: e);
                      },
                    ),
                    IconButton(
                      icon: const Icon(Icons.delete_outline, size: 20, color: Colors.red),
                      onPressed: () {
                        Navigator.pop(ctx);
                        _deleteEntry(e, item, date);
                      },
                    ),
                  ]),
                ),
            ]);
        final receipts = ((r['receipts'] as List?) ?? []).map((x) => Map<String, dynamic>.from(x as Map)).toList();
        return SafeArea(
          child: SizedBox(
            height: MediaQuery.of(ctx).size.height * 0.7,
            child: ListView(padding: const EdgeInsets.all(16), children: [
              Text('$item · ${_dd(r['date'])}', style: const TextStyle(fontSize: 17, fontWeight: FontWeight.w800)),
              const SizedBox(height: 4),
              Text(
                'Opening ${_q(r['opening'])} + received ${_q(r['received'])} − closing ${_q(r['closing'])} = '
                'consumption ${_q(r['consumption'])} $unit · ${_m(r['consumption_value'])}',
                style: const TextStyle(fontSize: 12),
              ),
              if (r['rate'] != null) Text('Rate ${_m(r['rate'])} per $unit (${r['rate_from'] ?? ''})', style: const TextStyle(fontSize: 11)),
              if ('${r['note'] ?? ''}'.isNotEmpty)
                Padding(
                  padding: const EdgeInsets.only(top: 4),
                  child: Text('${r['note']}', style: TextStyle(fontSize: 11, color: Colors.orange.shade900)),
                ),
              const Divider(height: 24),
              entries('Opening (stock entered)', '${r['date']}', (r['opening_entries'] as List?) ?? []),
              const Divider(height: 24),
              entries('Closing (stock entered next day)', '${r['closing_date']}', (r['closing_entries'] as List?) ?? []),
              const Divider(height: 24),
              const Text('Received (Packaging Material Entry)', style: TextStyle(fontWeight: FontWeight.w700)),
              if (receipts.isEmpty) const Text('None', style: TextStyle(fontSize: 12)),
              for (final x in receipts)
                Text('${_q(x['qty'])} ${x['unit']} · ${x['vendor'] ?? ''} · PO ${x['po'] ?? '-'}', style: const TextStyle(fontSize: 12)),
              const SizedBox(height: 6),
              const Text('Received quantities are corrected in Admin › Packaging Materials.', style: TextStyle(fontSize: 11, color: Colors.grey)),
            ]),
          ),
        );
      },
    );
  }

  @override
  Widget build(BuildContext context) {
    final d = _d ?? {};
    final rows = ((d['rows'] as List?) ?? []).map((e) => Map<String, dynamic>.from(e as Map)).toList();
    final summary = ((d['summary'] as List?) ?? []).map((e) => Map<String, dynamic>.from(e as Map)).toList();
    final totals = Map<String, dynamic>.from((d['totals'] as Map?) ?? {});
    final items = {for (final s in summary) '${s['item']}'}.toList()..sort();
    if (_item != null && !items.contains(_item)) items.insert(0, _item!);
    return Scaffold(
      appBar: AppBar(
        title: const Text('Packaging Material Inventory'),
        actions: [
          IconButton(icon: const Icon(Icons.download), tooltip: 'Excel', onPressed: _loading ? null : _download),
          IconButton(icon: const Icon(Icons.refresh), onPressed: _loading ? null : _load),
        ],
      ),
      body: RefreshIndicator(
        onRefresh: _load,
        child: ListView(padding: const EdgeInsets.all(12), children: [
          Row(children: [
            Expanded(child: OutlinedButton.icon(icon: const Icon(Icons.event, size: 18), label: Text('From ${_show.format(_start)}'), onPressed: () => _pickDate(true))),
            const SizedBox(width: 8),
            Expanded(child: OutlinedButton.icon(icon: const Icon(Icons.event, size: 18), label: Text('To ${_show.format(_end)}'), onPressed: () => _pickDate(false))),
          ]),
          const SizedBox(height: 8),
          DropdownButtonFormField<String?>(
            key: ValueKey('pkitem|$_item|${items.length}'),
            initialValue: _item,
            isExpanded: true,
            decoration: const InputDecoration(labelText: 'Item', isDense: true, border: OutlineInputBorder()),
            items: [
              const DropdownMenuItem<String?>(value: null, child: Text('All packaging items')),
              for (final i in items) DropdownMenuItem<String?>(value: i, child: Text(i)),
            ],
            onChanged: (v) {
              setState(() => _item = v);
              _load();
            },
          ),
          const SizedBox(height: 6),
          Text(
            'Opening = packaging stock entered on the control date · Received = Packaging Material Entry of that control date · '
            'Closing = stock entered on the next date · Consumption = opening + received − closing. Values at the PO rate. '
            'Tap a row to correct, delete or add a stock entry.',
            style: TextStyle(fontSize: 11, color: Colors.grey.shade700),
          ),
          if (_loading) const LinearProgressIndicator(),
          if (_error != null) Padding(padding: const EdgeInsets.all(12), child: Text(_error!, style: const TextStyle(color: Colors.red))),
          if (_d != null && rows.isEmpty && !_loading)
            const Padding(padding: EdgeInsets.all(16), child: Text('No packaging stock or packaging entries for these dates.')),
          if (summary.isNotEmpty) ...[
            const SizedBox(height: 10),
            Text('Summary · consumption value ${_m(totals['consumption_value'])} · received ${_m(totals['received_value'])}',
                style: const TextStyle(fontWeight: FontWeight.w700)),
            const SizedBox(height: 4),
            SingleChildScrollView(
              scrollDirection: Axis.horizontal,
              child: DataTable(
                headingRowHeight: 34,
                dataRowMinHeight: 30,
                dataRowMaxHeight: 40,
                columnSpacing: 16,
                columns: const [
                  DataColumn(label: Text('Item')),
                  DataColumn(label: Text('Unit')),
                  DataColumn(label: Text('Opening'), numeric: true),
                  DataColumn(label: Text('Received'), numeric: true),
                  DataColumn(label: Text('Closing'), numeric: true),
                  DataColumn(label: Text('Consumption'), numeric: true),
                  DataColumn(label: Text('Value'), numeric: true),
                  DataColumn(label: Text('Days missing'), numeric: true),
                ],
                rows: [
                  for (final s in summary)
                    DataRow(cells: [
                      DataCell(Text('${s['item']}')),
                      DataCell(Text('${s['unit']}')),
                      DataCell(Text(_q(s['opening']))),
                      DataCell(Text(_q(s['received']))),
                      DataCell(Text(_q(s['closing']))),
                      DataCell(Text(_q(s['consumption']), style: const TextStyle(fontWeight: FontWeight.w700))),
                      DataCell(Text(_m(s['consumption_value']))),
                      DataCell(Text('${s['days_missing']}', style: TextStyle(color: (s['days_missing'] ?? 0) > 0 ? Colors.red : null))),
                    ]),
                ],
              ),
            ),
          ],
          if (rows.isNotEmpty) ...[
            const SizedBox(height: 14),
            const Text('Control date wise', style: TextStyle(fontWeight: FontWeight.w700)),
            const SizedBox(height: 4),
            SingleChildScrollView(
              scrollDirection: Axis.horizontal,
              child: DataTable(
                headingRowHeight: 34,
                dataRowMinHeight: 30,
                dataRowMaxHeight: 44,
                columnSpacing: 14,
                showCheckboxColumn: false,
                columns: const [
                  DataColumn(label: Text('Date')),
                  DataColumn(label: Text('Item')),
                  DataColumn(label: Text('Unit')),
                  DataColumn(label: Text('Opening'), numeric: true),
                  DataColumn(label: Text('Received'), numeric: true),
                  DataColumn(label: Text('Closing'), numeric: true),
                  DataColumn(label: Text('Consumption'), numeric: true),
                  DataColumn(label: Text('Value'), numeric: true),
                  DataColumn(label: Text('')),
                ],
                rows: [
                  for (final r in rows)
                    DataRow(
                      onSelectChanged: (_) => _openRow(r),
                      cells: [
                        DataCell(Text(_dd(r['date']))),
                        DataCell(Text('${r['item']}')),
                        DataCell(Text('${r['unit']}')),
                        DataCell(Text(_q(r['opening']), style: TextStyle(color: r['opening'] == null ? Colors.red : null))),
                        DataCell(Text(_q(r['received']))),
                        DataCell(Text(_q(r['closing']), style: TextStyle(color: r['closing'] == null ? Colors.red : null))),
                        DataCell(Text(_q(r['consumption']),
                            style: TextStyle(
                                fontWeight: FontWeight.w700,
                                color: (r['consumption'] is num && (r['consumption'] as num) < 0) ? Colors.red : null))),
                        DataCell(Text(_m(r['consumption_value']))),
                        DataCell('${r['note'] ?? ''}'.isEmpty
                            ? const Icon(Icons.chevron_right, size: 18)
                            : Tooltip(message: '${r['note']}', child: Icon(Icons.info_outline, size: 18, color: Colors.orange.shade800))),
                      ],
                    ),
                ],
              ),
            ),
          ],
        ]),
      ),
    );
  }
}
