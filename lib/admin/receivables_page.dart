import 'dart:convert';
import 'dart:io' as io;

import 'package:file_picker/file_picker.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:http/http.dart' as http;
import 'package:intl/intl.dart';

import '../api_config.dart';
import '../utils/file_saver.dart';
import '../utils/report_upload.dart';

/// Admin › Receivables
/// Client-wise: outstanding = last saved outstanding + billed (Sales Report, control date)
/// − paid (bank statement deposits). Every calculation is saved and becomes the starting
/// outstanding for the next one.
class ReceivablesPage extends StatefulWidget {
  const ReceivablesPage({super.key});

  @override
  State<ReceivablesPage> createState() => _ReceivablesPageState();
}

class _ReceivablesPageState extends State<ReceivablesPage> with SingleTickerProviderStateMixin {
  late final TabController _tabs = TabController(length: 3, vsync: this);
  final _money = NumberFormat.currency(locale: 'en_IN', symbol: '₹', decimalDigits: 0);
  Map<String, dynamic>? _setup;
  bool _loadingSetup = true;
  String? _setupError;

  // calculation
  DateTime? _start;
  DateTime _end = DateTime.now();
  bool _calc = false;
  bool _exporting = false;
  Map<String, dynamic>? _r;
  final Set<String> _open = {};

  // setup edits
  final Map<String, String?> _partyEdits = {};
  final Map<String, String?> _payerEdits = {};
  bool _busy = false;

  // history
  List<Map<String, dynamic>> _history = [];

  @override
  void initState() {
    super.initState();
    _loadSetup(first: true);
  }

  @override
  void dispose() {
    _tabs.dispose();
    super.dispose();
  }

  String _iso(DateTime d) => DateFormat('yyyy-MM-dd').format(d);
  String _show(DateTime d) => DateFormat('dd-MM-yyyy').format(d);
  String _m(dynamic v) => v == null ? '-' : _money.format(v is num ? v : (double.tryParse('$v') ?? 0));
  String _dd(dynamic iso) {
    final d = DateTime.tryParse('${iso ?? ''}');
    return d == null ? '${iso ?? '-'}' : DateFormat('dd-MM-yy').format(d);
  }

  void _snack(String t, Color c) {
    if (mounted) ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(t), backgroundColor: c));
  }

  List<String> get _selected => ((_setup?['selected'] as List?) ?? []).map((e) => '$e').toList();

  Future<void> _loadSetup({bool first = false}) async {
    setState(() {
      _loadingSetup = true;
      _setupError = null;
    });
    try {
      final res = await http.get(Uri.parse('$baseUrl/receivables/setup'));
      if (res.statusCode != 200) throw Exception('Server error ${res.statusCode} - is the new server file installed?');
      final b = Map<String, dynamic>.from(jsonDecode(res.body) as Map);
      if (!mounted) return;
      setState(() {
        _setup = b;
        _partyEdits.clear();
        _payerEdits.clear();
      });
      if (first && _selected.isEmpty) _tabs.animateTo(1); // first time: setup
    } catch (e) {
      if (mounted) setState(() => _setupError = '$e');
    } finally {
      if (mounted) setState(() => _loadingSetup = false);
    }
  }

  Future<bool> _post(String path, Map<String, dynamic> body) async {
    try {
      final res = await http.post(Uri.parse('$baseUrl$path'), headers: {'Content-Type': 'application/json'}, body: jsonEncode(body));
      if (res.statusCode == 200) return true;
      String msg = 'Server error ${res.statusCode}';
      try {
        msg = '${(jsonDecode(res.body) as Map)['message'] ?? msg}';
      } catch (_) {}
      _snack(msg, Colors.red);
    } catch (e) {
      _snack('$e', Colors.red);
    }
    return false;
  }

  Future<void> _upload(String type) async {
    final picked = await FilePicker.platform.pickFiles(type: FileType.custom, allowedExtensions: const ['xlsx', 'xls'], withData: true);
    if (picked == null || picked.files.isEmpty) return;
    final file = picked.files.single;
    if (!file.name.toLowerCase().endsWith('.xlsx')) {
      _snack('Please save the file as Excel Workbook (.xlsx) and choose it again', Colors.red);
      return;
    }
    List<int>? bytes = file.bytes;
    if (bytes == null && !kIsWeb && file.path != null) bytes = await io.File(file.path!).readAsBytes();
    if (bytes == null) {
      _snack('Could not read the file', Colors.red);
      return;
    }
    setState(() => _busy = true);
    final b = await uploadReport(reportType: type, fileName: file.name, bytes: bytes);
    if (mounted) setState(() => _busy = false);
    _snack('${b['message'] ?? (b['success'] == true ? 'Saved' : 'Upload failed')}', b['success'] == true ? Colors.green : Colors.red);
    if (b['success'] == true) _loadSetup();
  }

  // ---------------- client statements (payment advice / ledger) ----------------
  String? _stmtClient;

  Future<void> _uploadStatement() async {
    final c = _stmtClient;
    if (c == null) {
      _snack('Choose the client first', Colors.red);
      return;
    }
    final picked = await FilePicker.platform.pickFiles(type: FileType.custom, allowedExtensions: const ['csv', 'xlsx'], withData: true);
    if (picked == null || picked.files.isEmpty) return;
    final file = picked.files.single;
    List<int>? bytes = file.bytes;
    if (bytes == null && !kIsWeb && file.path != null) bytes = await io.File(file.path!).readAsBytes();
    if (bytes == null) {
      _snack('Could not read the file', Colors.red);
      return;
    }
    setState(() => _busy = true);
    try {
      Map<String, String>? mapping;
      for (var attempt = 0; attempt < 3; attempt++) {
        final res = await http.post(Uri.parse('$baseUrl/receivables/statement'),
            headers: {'Content-Type': 'application/json'},
            body: jsonEncode({'client': c, 'filename': file.name, 'file_b64': base64Encode(bytes), if (mapping != null) 'mapping': mapping}));
        String msg = 'Server error ${res.statusCode}';
        bool ok = false;
        List<String> headers = [];
        try {
          final b = jsonDecode(res.body) as Map;
          msg = '${b['message'] ?? msg}';
          ok = res.statusCode == 200 && b['success'] == true;
          if (b['needs_mapping'] == true) headers = ((b['headers'] as List?) ?? []).map((e) => '$e').toList();
        } catch (_) {
          if (res.statusCode == 404) msg = 'The server is older - install the new server file first';
        }
        if (!ok && headers.isNotEmpty && mounted) {
          // a ledger in another layout: say which column is which
          setState(() => _busy = false);
          mapping = await _askColumns(headers, file.name);
          if (mapping == null) return;
          setState(() => _busy = true);
          continue;
        }
        _snack(msg, ok ? Colors.green : Colors.red);
        if (ok) _loadSetup();
        return;
      }
    } catch (e) {
      _snack('Upload failed: $e', Colors.red);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  /// Which column of a client's ledger is the invoice / reference no., the amount, the date ...
  Future<Map<String, String>?> _askColumns(List<String> headers, String fileName) async {
    const fields = [
      ['ref', 'Invoice / reference no. *', 'our invoice no., order no. or Party PO / GRN no.'],
      ['amount', 'Amount', 'one amount column'],
      ['debit', 'Debit', 'or debit + credit columns'],
      ['credit', 'Credit', ''],
      ['date', 'Date', ''],
      ['type', 'Type / description', 'Invoice, Payment, Debit note ...'],
      ['utr', 'UTR / cheque no.', 'payments'],
      ['cleared', 'Paid / cleared (date or status)', 'optional - without it, payments clear the oldest invoices'],
    ];
    final chosen = <String, String?>{};
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => StatefulBuilder(
        builder: (ctx, setD) => AlertDialog(
          title: Text('Columns of $fileName', style: const TextStyle(fontSize: 16)),
          content: SizedBox(
            width: 440,
            child: ListView(shrinkWrap: true, children: [
              const Text('This ledger is in a layout the app does not know yet. Choose the columns once for this file.',
                  style: TextStyle(fontSize: 11)),
              for (final f in fields)
                Padding(
                  padding: const EdgeInsets.only(top: 8),
                  child: DropdownButtonFormField<String?>(
                    initialValue: chosen[f[0]],
                    isExpanded: true,
                    decoration: InputDecoration(labelText: f[1], helperText: f[2].isEmpty ? null : f[2], isDense: true),
                    items: [
                      const DropdownMenuItem<String?>(value: null, child: Text('— none —', style: TextStyle(fontSize: 12))),
                      for (final h in headers) DropdownMenuItem<String?>(value: h, child: Text(h, style: const TextStyle(fontSize: 12), overflow: TextOverflow.ellipsis)),
                    ],
                    onChanged: (v) => setD(() => chosen[f[0]] = v),
                  ),
                ),
            ]),
          ),
          actions: [
            TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('CANCEL')),
            TextButton(
              onPressed: chosen['ref'] == null || (chosen['amount'] == null && chosen['debit'] == null && chosen['credit'] == null)
                  ? null
                  : () => Navigator.pop(ctx, true),
              child: const Text('READ FILE'),
            ),
          ],
        ),
      ),
    );
    if (ok != true) return null;
    return {for (final e in chosen.entries) if (e.value != null) e.key: e.value!};
  }

  Future<void> _deleteStatement(Map<String, dynamic> u) async {
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: Text('Remove ${u['filename'] ?? 'this file'}?'),
        content: const Text('Lines saved from this file are removed (lines also in a later file stay with that file).'),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('CANCEL')),
          TextButton(onPressed: () => Navigator.pop(ctx, true), child: const Text('REMOVE', style: TextStyle(color: Colors.red))),
        ],
      ),
    );
    if (ok == true && await _post('/receivables/statement/delete', {'upload_id': u['id']})) _loadSetup();
  }

  void _openInvoices(String client) {
    Navigator.push(context, MaterialPageRoute(builder: (_) => ReceivableInvoicesPage(client: client, end: _end)));
  }

  // ---------------- clients ----------------
  Future<void> _addClients() async {
    final all = ((_setup?['clients_all'] as List?) ?? []).map((e) => '$e').toList();
    final chosen = <String>{};
    final newName = TextEditingController();
    var q = '';
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => StatefulBuilder(builder: (ctx, setD) {
        final shown = all.where((c) => !_selected.contains(c) && (q.isEmpty || c.toLowerCase().contains(q))).toList();
        return AlertDialog(
          title: const Text('Clients for Receivables'),
          content: SizedBox(
            width: 440,
            height: 460,
            child: Column(children: [
              TextField(
                decoration: const InputDecoration(prefixIcon: Icon(Icons.search), hintText: 'Search client', isDense: true),
                onChanged: (v) => setD(() => q = v.trim().toLowerCase()),
              ),
              Expanded(
                child: ListView(children: [
                  for (final c in shown)
                    CheckboxListTile(
                      dense: true,
                      value: chosen.contains(c),
                      title: Text(c, style: const TextStyle(fontSize: 13)),
                      onChanged: (v) => setD(() => v == true ? chosen.add(c) : chosen.remove(c)),
                    ),
                ]),
              ),
              TextField(
                controller: newName,
                decoration: const InputDecoration(
                  labelText: 'Or a group name (e.g. Zomato Hyperpure)',
                  helperText: 'For a client that pays for several branches',
                  isDense: true,
                ),
              ),
            ]),
          ),
          actions: [
            TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('CANCEL')),
            TextButton(onPressed: () => Navigator.pop(ctx, true), child: const Text('ADD')),
          ],
        );
      }),
    );
    final extra = newName.text.trim();
    newName.dispose();
    if (ok != true) return;
    final add = [...chosen, if (extra.isNotEmpty) extra];
    if (add.isEmpty) return;
    if (await _post('/receivables/clients', {'add': add})) _loadSetup();
  }

  Future<void> _removeClient(String c) async {
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: Text('Remove $c from Receivables?'),
        content: const Text('Its matches and saved outstanding are kept - adding it again brings them back.'),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('CANCEL')),
          TextButton(onPressed: () => Navigator.pop(ctx, true), child: const Text('REMOVE')),
        ],
      ),
    );
    if (ok == true && await _post('/receivables/clients', {'remove': [c]})) _loadSetup();
  }

  // ---------------- matches ----------------
  Future<void> _saveParties() async {
    final rows = _partyEdits.entries.map((e) => {'party': e.key, 'client': e.value}).toList();
    if (rows.isEmpty) return;
    if (await _post('/receivables/party_map', {'rows': rows})) {
      _snack('Sales Report matches saved', Colors.green);
      _loadSetup();
    }
  }

  Future<void> _savePayers() async {
    final rows = _payerEdits.entries.map((e) => {'pattern': e.key, 'client': e.value}).toList();
    if (rows.isEmpty) return;
    if (await _post('/receivables/payer_map', {'rows': rows})) {
      _snack('Bank matches saved', Colors.green);
      _loadSetup();
    }
  }

  Future<void> _editRule({String? pattern, String? client, String? prefill}) async {
    final p = TextEditingController(text: pattern ?? prefill ?? '');
    String? c = client;
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => StatefulBuilder(
        builder: (ctx, setD) => AlertDialog(
          title: Text(pattern == null ? 'Add bank match' : 'Edit bank match'),
          content: Column(mainAxisSize: MainAxisSize.min, children: [
            TextField(
              controller: p,
              decoration: const InputDecoration(
                labelText: 'Text in the bank remarks',
                helperText: 'e.g. ZOMATO HYPERPURE, or the UPI id XX6688@YBL',
              ),
            ),
            const SizedBox(height: 10),
            DropdownButtonFormField<String>(
              initialValue: _selected.contains(c) ? c : null,
              isExpanded: true,
              decoration: const InputDecoration(labelText: 'Client'),
              items: [for (final s in _selected) DropdownMenuItem(value: s, child: Text(s, overflow: TextOverflow.ellipsis))],
              onChanged: (v) => setD(() => c = v),
            ),
          ]),
          actions: [
            if (pattern != null)
              TextButton(
                onPressed: () => Navigator.pop(ctx, null),
                child: const Text('CANCEL'),
              ),
            if (pattern != null)
              TextButton(
                onPressed: () {
                  c = null;
                  Navigator.pop(ctx, true);
                },
                child: const Text('DELETE', style: TextStyle(color: Colors.red)),
              ),
            if (pattern == null) TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('CANCEL')),
            TextButton(onPressed: () => Navigator.pop(ctx, true), child: const Text('SAVE')),
          ],
        ),
      ),
    );
    final text = p.text.trim();
    p.dispose();
    if (ok != true) return;
    if (text.isEmpty && c != null) return;
    if (await _post('/receivables/payer_map', {
      'rows': [
        {'pattern': text.isEmpty ? pattern : text, 'old_pattern': pattern, 'client': c}
      ]
    })) {
      _loadSetup();
    }
  }

  // ---------------- opening outstanding ----------------
  Future<void> _enterOpening([List<String>? only]) async {
    final clients = only ?? _selected;
    if (clients.isEmpty) return;
    DateTime ref = DateTime.now().subtract(const Duration(days: 1));
    final ctrls = {for (final c in clients) c: TextEditingController()};
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => StatefulBuilder(
        builder: (ctx, setD) => AlertDialog(
          title: const Text('Outstanding on a reference date'),
          content: SizedBox(
            width: 440,
            child: ListView(shrinkWrap: true, children: [
              OutlinedButton.icon(
                icon: const Icon(Icons.calendar_month_outlined),
                label: Text('Reference date ${_show(ref)}'),
                onPressed: () async {
                  final p = await showDatePicker(context: ctx, initialDate: ref, firstDate: DateTime(2020), lastDate: DateTime.now());
                  if (p != null) setD(() => ref = p);
                },
              ),
              const Padding(
                padding: EdgeInsets.symmetric(vertical: 6),
                child: Text('Amount each client owed at the end of that date (after its payments). Leave empty to skip.',
                    style: TextStyle(fontSize: 11)),
              ),
              for (final c in clients)
                Padding(
                  padding: const EdgeInsets.symmetric(vertical: 4),
                  child: TextField(
                    controller: ctrls[c],
                    keyboardType: const TextInputType.numberWithOptions(decimal: true, signed: true),
                    decoration: InputDecoration(labelText: c, prefixText: '₹ ', isDense: true),
                  ),
                ),
            ]),
          ),
          actions: [
            TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('CANCEL')),
            TextButton(onPressed: () => Navigator.pop(ctx, true), child: const Text('SAVE')),
          ],
        ),
      ),
    );
    final rows = [
      for (final c in clients)
        if (double.tryParse(ctrls[c]!.text.trim().replaceAll(',', '')) != null)
          {'client': c, 'as_of': _iso(ref), 'outstanding': double.parse(ctrls[c]!.text.trim().replaceAll(',', ''))}
    ];
    for (final c in ctrls.values) {
      c.dispose();
    }
    if (ok != true || rows.isEmpty) return;
    if (await _post('/receivables/opening', {'rows': rows})) {
      _snack('Outstanding saved for ${rows.length} client(s)', Colors.green);
      _loadSetup();
    }
  }

  // ---------------- calculation ----------------
  Future<void> _calculate({required bool save}) async {
    setState(() => _calc = true);
    try {
      final body = {'end': _iso(_end), if (_start != null) 'start': _iso(_start!)};
      final res = save
          ? await http.post(Uri.parse('$baseUrl/receivables/calculate'), headers: {'Content-Type': 'application/json'}, body: jsonEncode(body))
          : await http.get(Uri.parse('$baseUrl/receivables/calculate').replace(queryParameters: body));
      final b = Map<String, dynamic>.from(jsonDecode(res.body) as Map);
      if (res.statusCode != 200) throw Exception(b['message'] ?? 'Server error ${res.statusCode}');
      if (!mounted) return;
      setState(() {
        _r = b;
        _open.clear();
      });
      if (save) {
        final n = ((b['rows'] as List?) ?? []).where((x) => (x as Map)['saved'] == true).length;
        _snack('Worked out and saved for $n client(s) on ${_show(_end)}', Colors.green);
        _loadSetup();
      }
    } catch (e) {
      _snack('$e', Colors.red);
    } finally {
      if (mounted) setState(() => _calc = false);
    }
  }

  Future<void> _download() async {
    setState(() => _exporting = true);
    try {
      final q = {'end': _iso(_end), if (_start != null) 'start': _iso(_start!)};
      final res = await http.get(Uri.parse('$baseUrl/receivables/export').replace(queryParameters: q));
      if (res.statusCode != 200) throw Exception('Server error ${res.statusCode}');
      if (!mounted) return;
      await saveOrShareFile(context, bytes: res.bodyBytes, fileName: 'RECEIVABLES_${_iso(_end)}.xlsx');
    } catch (e) {
      _snack('Download failed: $e', Colors.red);
    } finally {
      if (mounted) setState(() => _exporting = false);
    }
  }

  Future<void> _loadHistory() async {
    try {
      final res = await http.get(Uri.parse('$baseUrl/receivables/history'));
      if (res.statusCode == 200 && mounted) {
        setState(() => _history = (((jsonDecode(res.body) as Map)['rows'] as List?) ?? []).map((e) => Map<String, dynamic>.from(e as Map)).toList());
      }
    } catch (_) {}
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(
        title: const Text('Receivables'),
        bottom: TabBar(
          controller: _tabs,
          onTap: (i) {
            if (i == 2) _loadHistory();
          },
          tabs: const [Tab(text: 'Receivables'), Tab(text: 'Setup'), Tab(text: 'History')],
        ),
        actions: [
          IconButton(
            tooltip: 'Download Excel',
            icon: _exporting
                ? const SizedBox(width: 20, height: 20, child: CircularProgressIndicator(strokeWidth: 2))
                : const Icon(Icons.download),
            onPressed: _r == null || _exporting ? null : _download,
          ),
        ],
      ),
      body: _loadingSetup && _setup == null
          ? const Center(child: CircularProgressIndicator())
          : _setupError != null && _setup == null
              ? Center(child: Padding(padding: const EdgeInsets.all(16), child: Text(_setupError!, style: const TextStyle(color: Colors.red))))
              : TabBarView(controller: _tabs, children: [_calcTab(), _setupTab(), _historyTab()]),
    );
  }

  // ---------------- tab 1 ----------------
  Widget _calcTab() {
    final rows = ((_r?['rows'] as List?) ?? []).map((e) => Map<String, dynamic>.from(e as Map)).toList();
    final t = Map<String, dynamic>.from((_r?['totals'] as Map?) ?? {});
    final unmatched = ((_r?['unmatched_deposits'] as List?) ?? []).map((e) => Map<String, dynamic>.from(e as Map)).toList();
    final needs = ((_r?['needs_opening'] as List?) ?? []).map((e) => '$e').toList();
    return ListView(padding: const EdgeInsets.fromLTRB(12, 12, 12, 32), children: [
      if (_selected.isEmpty)
        Card(
          color: Colors.orange.shade50,
          child: ListTile(
            leading: const Icon(Icons.info_outline, color: Colors.orange),
            title: const Text('First time: open Setup - choose clients, match the Sales Report and the bank statement, enter the outstanding.'),
            onTap: () => _tabs.animateTo(1),
          ),
        ),
      Card(
        child: Padding(
          padding: const EdgeInsets.all(12),
          child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
            Wrap(spacing: 10, runSpacing: 10, crossAxisAlignment: WrapCrossAlignment.center, children: [
              OutlinedButton.icon(
                style: OutlinedButton.styleFrom(minimumSize: const Size(64, 44)),
                icon: const Icon(Icons.calendar_month_outlined),
                label: Text(_start == null ? 'From: last saved outstanding' : 'From ${_show(_start!)}'),
                onPressed: () async {
                  final p = await showDatePicker(context: context, initialDate: _start ?? _end, firstDate: DateTime(2020), lastDate: DateTime.now());
                  if (p != null) setState(() => _start = p.isAfter(_end) ? _end : p);
                },
              ),
              if (_start != null) IconButton(tooltip: 'From the last saved outstanding', icon: const Icon(Icons.clear), onPressed: () => setState(() => _start = null)),
              OutlinedButton.icon(
                style: OutlinedButton.styleFrom(minimumSize: const Size(64, 44)),
                icon: const Icon(Icons.event),
                label: Text('Outstanding on ${_show(_end)}'),
                onPressed: () async {
                  final p = await showDatePicker(context: context, initialDate: _end, firstDate: DateTime(2020), lastDate: DateTime.now());
                  if (p != null) setState(() => _end = p);
                },
              ),
            ]),
            const SizedBox(height: 10),
            Row(children: [
              Expanded(
                child: OutlinedButton(
                  style: OutlinedButton.styleFrom(minimumSize: const Size(64, 46)),
                  onPressed: _calc ? null : () => _calculate(save: false),
                  child: const Text('Preview'),
                ),
              ),
              const SizedBox(width: 10),
              Expanded(
                flex: 2,
                child: ElevatedButton.icon(
                  style: ElevatedButton.styleFrom(minimumSize: const Size(64, 46)),
                  icon: _calc
                      ? const SizedBox(width: 16, height: 16, child: CircularProgressIndicator(strokeWidth: 2))
                      : const Icon(Icons.calculate_outlined),
                  label: const Text('Calculate & save'),
                  onPressed: _calc ? null : () => _calculate(save: true),
                ),
              ),
            ]),
            const SizedBox(height: 6),
            Text(
              'Outstanding = last saved outstanding (entered, or saved by the last calculation) + billed in the Sales Report '
              '(control date) − paid (bank deposits matched to the client) − what the client kept back on paid invoices '
              '(TDS, debit notes - from its payment advice / ledger). "Calculate & save" keeps the result for that date: '
              'it is the starting outstanding next time. Tap a client for its invoice-wise status.',
              style: TextStyle(fontSize: 11, color: Colors.grey.shade700),
            ),
          ]),
        ),
      ),
      if (_r != null) ...[
        Card(
          child: Padding(
            padding: const EdgeInsets.all(12),
            child: Wrap(spacing: 18, runSpacing: 10, children: [
              _kv('Clients', '${t['clients']}'),
              _kv('Billed', _m(t['billed'])),
              _kv('Paid', _m(t['paid'])),
              if ((t['deducted'] ?? 0) != 0) _kv('Kept back (TDS, debit notes)', _m(t['deducted'])),
              _kv('Outstanding', _m(t['outstanding']), color: Colors.indigo.shade800),
              _kv('Pending invoices', _m(t['pending_invoices'])),
            ]),
          ),
        ),
        if (needs.isNotEmpty)
          Card(
            color: Colors.red.shade50,
            child: ListTile(
              leading: const Icon(Icons.edit_note, color: Colors.red),
              title: Text('No starting outstanding for: ${needs.join(', ')}'),
              subtitle: const Text('Tap to enter their outstanding on a reference date'),
              onTap: () => _enterOpening(needs),
            ),
          ),
        for (final x in rows) _clientCard(x),
        if (unmatched.isNotEmpty) ...[
          const SizedBox(height: 10),
          Text('Deposits not matched to a client (${unmatched.length})', style: const TextStyle(fontWeight: FontWeight.w700)),
          const Text('Tap one to match its bank text to a client.', style: TextStyle(fontSize: 11)),
          for (final u in unmatched.take(30))
            ListTile(
              dense: true,
              title: Text('${u['pattern']}', style: const TextStyle(fontSize: 12, fontWeight: FontWeight.w600)),
              subtitle: Text('${u['count']} deposit(s) · ${u['example']}', maxLines: 2, overflow: TextOverflow.ellipsis, style: const TextStyle(fontSize: 11)),
              trailing: Text(_m(u['amount'])),
              onTap: () => _editRule(prefill: '${u['pattern']}'),
            ),
        ],
      ],
    ]);
  }

  Widget _kv(String k, String v, {Color? color}) => Column(crossAxisAlignment: CrossAxisAlignment.start, mainAxisSize: MainAxisSize.min, children: [
        Text(k, style: TextStyle(fontSize: 11, color: Colors.grey.shade700)),
        Text(v, style: TextStyle(fontSize: 16, fontWeight: FontWeight.w800, color: color)),
      ]);

  Widget _clientCard(Map<String, dynamic> x) {
    final c = '${x['client']}';
    final open = _open.contains(c);
    final bills = ((x['bills'] as List?) ?? []).map((e) => Map<String, dynamic>.from(e as Map)).toList();
    final pays = ((x['paid_list'] as List?) ?? []).map((e) => Map<String, dynamic>.from(e as Map)).toList();
    final sm = ((x['sales_days_missing'] as List?) ?? []).length;
    final bm = ((x['bank_days_missing'] as List?) ?? []).length;
    final ded = Map<String, dynamic>.from((x['deductions'] as Map?) ?? {});
    final sum = Map<String, dynamic>.from((x['invoice_summary'] as Map?) ?? {});
    final stmt = x['invoice_mode'] == 'statement';
    return Card(
      key: ValueKey('rc-$c'),
      margin: const EdgeInsets.symmetric(vertical: 4),
      child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
        ListTile(
          title: Text(c, style: const TextStyle(fontWeight: FontWeight.w700)),
          subtitle: Text(
            '${x['base_date'] == null ? 'No starting outstanding' : 'Outstanding ${_m(x['base_amount'])} on ${_dd(x['base_date'])} (${x['base_kind']})'}\n'
            '${_dd(x['from'])} to ${_dd(x['end'])}: billed ${_m(x['billed'])} (${x['invoices']} inv.) · paid ${_m(x['paid'])} (${x['payments']})'
            '${(x['deducted'] ?? 0) != 0 ? '\nKept back ${_m(x['deducted'])}: TDS ${_m(ded['tds'])} · debit notes ${_m(ded['debit_notes'])} · other ${_m(ded['other_diff'])}' : ''}'
            '\nPending invoices: ${(sum['pending'] ?? 0) + (sum['booked'] ?? 0) + (sum['part_paid'] ?? 0)} · ${_m(sum['pending_amount'])}'
            '${stmt ? ' (client statement up to ${_dd(x['statement_upto'])})' : ' (payments put on oldest invoices)'}'
            '${(x['payments_not_in_bank'] ?? 0) > 0 ? '\n${x['payments_not_in_bank']} statement payment(s) not found in the bank statements' : ''}'
            '${(x['parties_mapped'] ?? 0) == 0 ? '\nNo Sales Report party matched to this client' : ''}'
            '${(x['bank_texts_mapped'] ?? 0) == 0 ? '\nNo bank text matched to this client' : ''}'
            '${sm > 0 ? '\nSales Report missing for $sm day(s)' : ''}${bm > 0 ? '\nBank statement missing for $bm day(s)' : ''}',
            style: const TextStyle(fontSize: 11),
          ),
          isThreeLine: true,
          trailing: Text(_m(x['outstanding']),
              style: TextStyle(fontWeight: FontWeight.w800, fontSize: 15, color: x['outstanding'] == null ? Colors.grey : Colors.indigo.shade800)),
          onTap: () => setState(() => open ? _open.remove(c) : _open.add(c)),
        ),
        if (open) ...[
          Padding(
            padding: const EdgeInsets.fromLTRB(12, 0, 12, 6),
            child: Align(
              alignment: Alignment.centerLeft,
              child: FilledButton.tonalIcon(
                icon: const Icon(Icons.receipt_long, size: 18),
                label: const Text('Invoice-wise status'),
                onPressed: () => _openInvoices(c),
              ),
            ),
          ),
          if (bills.isNotEmpty)
            Padding(
              padding: const EdgeInsets.fromLTRB(16, 0, 16, 4),
              child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                const Text('Invoices', style: TextStyle(fontWeight: FontWeight.w700, fontSize: 12)),
                for (final b in bills)
                  Text('${_dd(b['date'])} · ${b['invoice']} · ${b['party']} · ${_m(b['amount'])}', style: const TextStyle(fontSize: 11)),
              ]),
            ),
          if (pays.isNotEmpty)
            Padding(
              padding: const EdgeInsets.fromLTRB(16, 4, 16, 10),
              child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                const Text('Payments', style: TextStyle(fontWeight: FontWeight.w700, fontSize: 12)),
                for (final p in pays)
                  Text('${_dd(p['date'])} · ${_m(p['amount'])} · ${p['remarks']}', maxLines: 2, overflow: TextOverflow.ellipsis, style: const TextStyle(fontSize: 11)),
              ]),
            ),
        ],
      ]),
    );
  }

  // ---------------- tab 2 ----------------
  Widget _setupTab() {
    final s = _setup ?? {};
    final parties = ((s['parties'] as List?) ?? []).map((e) => Map<String, dynamic>.from(e as Map)).toList();
    final payers = ((s['payers'] as List?) ?? []).map((e) => Map<String, dynamic>.from(e as Map)).toList();
    final rules = ((s['payer_rules'] as List?) ?? []).map((e) => Map<String, dynamic>.from(e as Map)).toList();
    final periods = ((s['bank_periods'] as List?) ?? []).map((e) => Map<String, dynamic>.from(e as Map)).toList();
    final last = Map<String, dynamic>.from((s['last_outstanding'] as Map?) ?? {});
    final noOpening = _selected.where((c) => !last.containsKey(c)).toList();
    Widget step(int n, String title, String sub, List<Widget> children) => Card(
          margin: const EdgeInsets.symmetric(vertical: 6),
          child: Padding(
            padding: const EdgeInsets.all(12),
            child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
              Row(children: [
                CircleAvatar(radius: 12, child: Text('$n', style: const TextStyle(fontSize: 12))),
                const SizedBox(width: 8),
                Expanded(child: Text(title, style: const TextStyle(fontWeight: FontWeight.w800))),
              ]),
              Padding(padding: const EdgeInsets.only(top: 4, bottom: 6), child: Text(sub, style: TextStyle(fontSize: 11, color: Colors.grey.shade700))),
              ...children,
            ]),
          ),
        );
    return ListView(padding: const EdgeInsets.fromLTRB(12, 8, 12, 32), children: [
      if (_busy) const LinearProgressIndicator(minHeight: 2),
      step(1, 'Clients', 'Clients whose receivables are worked out. They stay selected; add more any time.', [
        Wrap(spacing: 6, runSpacing: 6, children: [
          for (final c in _selected) InputChip(label: Text(c, style: const TextStyle(fontSize: 12)), onDeleted: () => _removeClient(c)),
        ]),
        const SizedBox(height: 6),
        OutlinedButton.icon(icon: const Icon(Icons.person_add_alt), label: const Text('Add clients'), onPressed: _addClients),
      ]),
      step(2, 'Sales Report - match party names',
          'Upload the Sales Report with all clients\' invoices, then match each party name to a client. Billed = invoice total, by control date. '
              'Data: ${s['sales_from'] ?? '-'} to ${s['sales_to'] ?? '-'}', [
        OutlinedButton.icon(icon: const Icon(Icons.upload_file), label: const Text('Upload Sales Report (.xlsx)'), onPressed: _busy ? null : () => _upload('sales')),
        const SizedBox(height: 6),
        if (_selected.isEmpty) const Text('Add clients first (step 1).', style: TextStyle(fontSize: 12, color: Colors.red)),
        for (final p in parties) _partyRow(p),
        if (parties.isNotEmpty)
          Align(
            alignment: Alignment.centerRight,
            child: ElevatedButton(onPressed: _partyEdits.isEmpty ? null : _saveParties, child: Text('Save matches (${_partyEdits.length})')),
          ),
      ]),
      step(3, 'Bank statement - match payments',
          'Upload bank statements (Excel). Each deposit is matched to a client by a text in its remarks - the sender name '
              '(e.g. ZOMATO HYPERPURE) or the UPI id. Statements uploaded: '
              '${periods.isEmpty ? 'none' : periods.map((p) => '${_dd(p['from'])}–${_dd(p['to'])}').toSet().join(', ')}', [
        OutlinedButton.icon(icon: const Icon(Icons.account_balance), label: const Text('Upload bank statement (.xlsx)'), onPressed: _busy ? null : () => _upload('bank')),
        const SizedBox(height: 6),
        if (rules.isNotEmpty) const Text('Saved bank matches (tap to edit)', style: TextStyle(fontWeight: FontWeight.w700, fontSize: 12)),
        for (final r in rules)
          ListTile(
            dense: true,
            leading: const Icon(Icons.link, size: 18),
            title: Text('${r['pattern']}', style: const TextStyle(fontSize: 12)),
            subtitle: Text('→ ${r['client']}', style: const TextStyle(fontSize: 11)),
            onTap: () => _editRule(pattern: '${r['pattern']}', client: '${r['client']}'),
          ),
        TextButton.icon(icon: const Icon(Icons.add_link), label: const Text('Add a bank match by hand'), onPressed: () => _editRule()),
        if (payers.any((p) => p['client'] == null)) ...[
          const Text('Payers in the statements not matched yet', style: TextStyle(fontWeight: FontWeight.w700, fontSize: 12)),
          for (final p in payers.where((p) => p['client'] == null).take(60)) _payerRow(p),
          Align(
            alignment: Alignment.centerRight,
            child: ElevatedButton(onPressed: _payerEdits.isEmpty ? null : _savePayers, child: Text('Save matches (${_payerEdits.length})')),
          ),
        ],
      ]),
      step(4, 'Client statements (optional) - invoice-wise',
          'Upload any client\'s ledger or payment advice, CSV or Excel. Zomato payment advice and Zepto ledger are read as they are; '
              'for another layout the app asks once which column is the invoice / reference no. and the amount. Each line is matched to our invoice by the '
              'Party PO (GRN no.), invoice no. or order no. in the Sales Report; it gives paid / pending per invoice and the TDS and '
              'debit notes kept back. Upload new files any time - lines already saved are updated, not counted twice.', [
        Row(children: [
          Expanded(child: _clientDropdown(_stmtClient, (v) => setState(() => _stmtClient = v))),
          const SizedBox(width: 8),
          OutlinedButton.icon(
            icon: const Icon(Icons.upload_file),
            label: const Text('Upload'),
            onPressed: _busy || _stmtClient == null ? null : _uploadStatement,
          ),
        ]),
        for (final u in ((s['statements'] as List?) ?? []).map((e) => Map<String, dynamic>.from(e as Map)))
          ListTile(
            dense: true,
            leading: const Icon(Icons.description_outlined, size: 18),
            title: Text('${u['client']} · ${u['src'] == 'zomato' ? 'Zomato payment advice' : u['src'] == 'zepto' ? 'Zepto ledger' : 'ledger'} · ${_dd(u['from'])} to ${_dd(u['to'])}',
                style: const TextStyle(fontSize: 12)),
            subtitle: Text('${u['filename'] ?? ''} · ${u['rows']} lines (${u['new']} new)', style: const TextStyle(fontSize: 11)),
            trailing: IconButton(icon: const Icon(Icons.delete_outline, size: 18), onPressed: () => _deleteStatement(u)),
          ),
      ]),
      step(5, 'Starting outstanding',
          'Enter once what each client owed on a reference date. After that every "Calculate & save" keeps the outstanding of that date for next time.', [
        if (noOpening.isNotEmpty) Text('Not entered yet: ${noOpening.join(', ')}', style: const TextStyle(fontSize: 12, color: Colors.red)),
        for (final c in _selected.where((c) => last.containsKey(c)))
          Text('$c: ${_m((last[c] as Map)['outstanding'])} on ${_dd((last[c] as Map)['as_of'])} (${(last[c] as Map)['kind']})', style: const TextStyle(fontSize: 12)),
        const SizedBox(height: 6),
        OutlinedButton.icon(
          icon: const Icon(Icons.edit_note),
          label: Text(noOpening.isNotEmpty ? 'Enter outstanding (${noOpening.length})' : 'Enter / correct an outstanding'),
          onPressed: _selected.isEmpty ? null : () => _enterOpening(noOpening.isNotEmpty ? noOpening : null),
        ),
      ]),
    ]);
  }

  Widget _clientDropdown(String? value, ValueChanged<String?> onChanged) => DropdownButton<String?>(
        value: _selected.contains(value) ? value : null,
        isExpanded: true,
        hint: const Text('Not matched', style: TextStyle(fontSize: 12)),
        items: [
          const DropdownMenuItem<String?>(value: null, child: Text('— not a receivables client —', style: TextStyle(fontSize: 12))),
          for (final c in _selected) DropdownMenuItem<String?>(value: c, child: Text(c, style: const TextStyle(fontSize: 12), overflow: TextOverflow.ellipsis)),
        ],
        onChanged: onChanged,
      );

  Widget _partyRow(Map<String, dynamic> p) {
    final name = '${p['party_name']}';
    final current = _partyEdits.containsKey(name) ? _partyEdits[name] : (p['client'] ?? p['suggested']);
    final suggestedOnly = p['client'] == null && p['suggested'] != null && !_partyEdits.containsKey(name);
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: 3),
      child: Row(children: [
        Expanded(
          flex: 3,
          child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
            Text(name, style: const TextStyle(fontSize: 12, fontWeight: FontWeight.w600)),
            Text('${p['invoices']} inv. · ${_m(p['amount'])}${suggestedOnly ? ' · suggested - save to keep' : ''}',
                style: TextStyle(fontSize: 10, color: suggestedOnly ? Colors.orange.shade900 : Colors.grey.shade700)),
          ]),
        ),
        const SizedBox(width: 8),
        Expanded(
          flex: 2,
          child: _clientDropdown(current, (v) => setState(() => _partyEdits[name] = v)),
        ),
        if (suggestedOnly)
          IconButton(
            tooltip: 'Use the suggestion',
            icon: const Icon(Icons.check, size: 18, color: Colors.green),
            onPressed: () => setState(() => _partyEdits[name] = '${p['suggested']}'),
          ),
      ]),
    );
  }

  Widget _payerRow(Map<String, dynamic> p) {
    final pat = '${p['pattern']}';
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: 3),
      child: Row(children: [
        Expanded(
          flex: 3,
          child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
            Text(pat, style: const TextStyle(fontSize: 12, fontWeight: FontWeight.w600)),
            Text('${p['count']} deposit(s) · ${_m(p['amount'])} · last ${_dd(p['last'])}', style: TextStyle(fontSize: 10, color: Colors.grey.shade700)),
            Text('${p['example']}', maxLines: 1, overflow: TextOverflow.ellipsis, style: TextStyle(fontSize: 10, color: Colors.grey.shade600)),
          ]),
        ),
        const SizedBox(width: 8),
        Expanded(flex: 2, child: _clientDropdown(_payerEdits[pat], (v) => setState(() => _payerEdits[pat] = v))),
      ]),
    );
  }

  // ---------------- tab 3 ----------------
  Widget _historyTab() {
    return RefreshIndicator(
      onRefresh: _loadHistory,
      child: ListView(padding: const EdgeInsets.fromLTRB(12, 12, 12, 32), children: [
        const Text('Saved outstanding (entered and calculated). The latest one before a calculation is its starting outstanding.',
            style: TextStyle(fontSize: 11)),
        if (_history.isEmpty) const Padding(padding: EdgeInsets.all(16), child: Text('Nothing saved yet.')),
        for (final h in _history)
          ListTile(
            dense: true,
            title: Text('${h['client']} · ${_dd(h['as_of'])}', style: const TextStyle(fontWeight: FontWeight.w600)),
            subtitle: Text(h['kind'] == 'entered'
                ? 'Entered by hand'
                : 'From ${_m(h['base_amount'])} on ${_dd(h['base_date'])} + billed ${_m(h['billed'])} − paid ${_m(h['paid'])}'
                    '${(h['deducted'] ?? 0) != 0 ? ' − kept back ${_m(h['deducted'])}' : ''}'),
            trailing: Row(mainAxisSize: MainAxisSize.min, children: [
              Text(_m(h['outstanding']), style: const TextStyle(fontWeight: FontWeight.w800)),
              IconButton(
                icon: const Icon(Icons.delete_outline, size: 18),
                onPressed: () async {
                  final ok = await showDialog<bool>(
                    context: context,
                    builder: (ctx) => AlertDialog(
                      title: Text('Delete the outstanding of ${h['client']} on ${_dd(h['as_of'])}?'),
                      actions: [
                        TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('CANCEL')),
                        TextButton(onPressed: () => Navigator.pop(ctx, true), child: const Text('DELETE', style: TextStyle(color: Colors.red))),
                      ],
                    ),
                  );
                  if (ok == true && await _post('/receivables/history/delete', {'client': h['client'], 'as_of': h['as_of']})) {
                    _loadHistory();
                    _loadSetup();
                  }
                },
              ),
            ]),
          ),
      ]),
    );
  }
}

/// Invoice-wise status of one client on a date.
class ReceivableInvoicesPage extends StatefulWidget {
  final String client;
  final DateTime end;
  const ReceivableInvoicesPage({super.key, required this.client, required this.end});

  @override
  State<ReceivableInvoicesPage> createState() => _ReceivableInvoicesPageState();
}

class _ReceivableInvoicesPageState extends State<ReceivableInvoicesPage> {
  final _money = NumberFormat.currency(locale: 'en_IN', symbol: '₹', decimalDigits: 0);
  final _money2 = NumberFormat.currency(locale: 'en_IN', symbol: '₹', decimalDigits: 2);
  Map<String, dynamic>? _d;
  String? _error;
  bool _loading = true;
  String _filter = 'open';
  String _q = '';

  @override
  void initState() {
    super.initState();
    _load();
  }

  String _m(dynamic v) => v == null ? '-' : _money.format(v is num ? v : (double.tryParse('$v') ?? 0));
  String _m2(dynamic v) => v == null ? '-' : _money2.format(v is num ? v : (double.tryParse('$v') ?? 0));
  String _dd(dynamic iso) {
    final d = DateTime.tryParse('${iso ?? ''}');
    return d == null ? '${iso ?? '-'}' : DateFormat('dd-MM-yy').format(d);
  }

  Future<void> _load() async {
    setState(() {
      _loading = true;
      _error = null;
    });
    try {
      final res = await http.get(Uri.parse('$baseUrl/receivables/invoices')
          .replace(queryParameters: {'client': widget.client, 'end': DateFormat('yyyy-MM-dd').format(widget.end)}));
      if (res.statusCode != 200) throw Exception('Server error ${res.statusCode} - is the new server file installed?');
      final b = Map<String, dynamic>.from(jsonDecode(res.body) as Map);
      if (mounted) setState(() => _d = b);
    } catch (e) {
      if (mounted) setState(() => _error = '$e');
    } finally {
      if (mounted) setState(() => _loading = false);
    }
  }

  List<Map<String, dynamic>> get _invoices => ((_d?['invoices'] as List?) ?? []).map((e) => Map<String, dynamic>.from(e as Map)).toList();

  Future<void> _link(String docRef, {String? current}) async {
    final options = _invoices.where((i) => i['status'] != 'paid' || '${i['invoice']}' == current).toList();
    var q = '';
    final chosen = await showDialog<String>(
      context: context,
      builder: (ctx) => StatefulBuilder(builder: (ctx, setD) {
        final shown = options
            .where((i) => q.isEmpty || '${i['invoice']} ${i['party_po']} ${i['billed']}'.toLowerCase().contains(q))
            .toList();
        return AlertDialog(
          title: Text('Match $docRef to our invoice'),
          content: SizedBox(
            width: 440,
            height: 420,
            child: Column(children: [
              TextField(
                decoration: const InputDecoration(prefixIcon: Icon(Icons.search), hintText: 'Invoice no., Party PO or amount', isDense: true),
                onChanged: (v) => setD(() => q = v.trim().toLowerCase()),
              ),
              Expanded(
                child: ListView(children: [
                  for (final i in shown)
                    ListTile(
                      dense: true,
                      title: Text('${i['invoice']} · ${_m(i['billed'])}', style: const TextStyle(fontSize: 13)),
                      subtitle: Text('${_dd(i['date'])} · ${i['party_po']} · ${i['party']}', style: const TextStyle(fontSize: 11)),
                      onTap: () => Navigator.pop(ctx, '${i['invoice']}'),
                    ),
                ]),
              ),
            ]),
          ),
          actions: [
            if (current != null) TextButton(onPressed: () => Navigator.pop(ctx, ''), child: const Text('REMOVE MATCH', style: TextStyle(color: Colors.red))),
            TextButton(onPressed: () => Navigator.pop(ctx), child: const Text('CANCEL')),
          ],
        );
      }),
    );
    if (chosen == null) return;
    try {
      final res = await http.post(Uri.parse('$baseUrl/receivables/link'),
          headers: {'Content-Type': 'application/json'},
          body: jsonEncode({'client': widget.client, 'doc_ref': docRef, 'invoice_no': chosen.isEmpty ? null : chosen}));
      if (res.statusCode != 200) throw Exception('Server error ${res.statusCode}');
      _load();
    } catch (e) {
      if (mounted) ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text('$e'), backgroundColor: Colors.red));
    }
  }

  static const _statusName = {
    'paid': 'Paid',
    'booked': 'Booked by client, not paid',
    'pending': 'Not paid',
    'part paid': 'Part paid',
  };

  Color _statusColor(String s) => s == 'paid'
      ? Colors.green.shade700
      : s == 'booked'
          ? Colors.blue.shade700
          : s == 'part paid'
              ? Colors.orange.shade800
              : Colors.red.shade700;

  @override
  Widget build(BuildContext context) {
    final d = _d ?? {};
    final sum = Map<String, dynamic>.from((d['summary'] as Map?) ?? {});
    final stmt = d['mode'] == 'statement';
    final unmatched = ((d['unmatched_lines'] as List?) ?? []).map((e) => Map<String, dynamic>.from(e as Map)).toList();
    final checks = ((d['payments_check'] as List?) ?? []).map((e) => Map<String, dynamic>.from(e as Map)).toList();
    final shown = _invoices.where((i) {
      final st = '${i['status']}';
      if (_filter == 'open' && st == 'paid') return false;
      if (_filter == 'paid' && st != 'paid') return false;
      if (_filter == 'booked' && st != 'booked') return false;
      if (_filter == 'check' && !('${i['matched_by'] ?? ''}'.contains('check') || ((i['other_diff'] ?? 0) as num).abs() >= 1)) return false;
      if (_q.isNotEmpty && !'${i['invoice']} ${i['party_po']} ${i['party']}'.toLowerCase().contains(_q)) return false;
      return true;
    }).toList();
    return Scaffold(
      appBar: AppBar(title: Text('${widget.client} · ${DateFormat('dd-MM-yyyy').format(widget.end)}')),
      body: _loading && _d == null
          ? const Center(child: CircularProgressIndicator())
          : _error != null
              ? Center(child: Padding(padding: const EdgeInsets.all(16), child: Text(_error!, style: const TextStyle(color: Colors.red))))
              : RefreshIndicator(
                  onRefresh: _load,
                  child: ListView(padding: const EdgeInsets.fromLTRB(12, 10, 12, 32), children: [
                    Card(
                      child: Padding(
                        padding: const EdgeInsets.all(12),
                        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                          Text(
                            stmt
                                ? 'From the client\'s payment advice / ledger (up to ${_dd(d['statement_upto'])}).'
                                : 'No client statement uploaded: bank payments after the starting outstanding are put on the oldest invoices first.',
                            style: const TextStyle(fontSize: 11),
                          ),
                          if (d['track_from'] != null)
                            Text('Invoices after the starting outstanding of ${_m(d['opening'])} on ${_dd(d['track_from'])}.',
                                style: const TextStyle(fontSize: 11)),
                          if (!stmt && (d['opening_left'] ?? 0) > 0)
                            Text('Starting outstanding not yet paid off: ${_m(d['opening_left'])}', style: const TextStyle(fontSize: 11, color: Colors.red)),
                          if (!stmt && (d['unapplied'] ?? 0) > 0)
                            Text('Paid more than these invoices (advance): ${_m(d['unapplied'])}', style: const TextStyle(fontSize: 11)),
                          const SizedBox(height: 8),
                          Wrap(spacing: 16, runSpacing: 8, children: [
                            _kv('Invoices', '${sum['invoices'] ?? 0}'),
                            _kv('Paid', '${sum['paid'] ?? 0}'),
                            if (stmt) _kv('Booked, not paid', '${sum['booked'] ?? 0} · ${_m(sum['booked_amount'])}'),
                            _kv(stmt ? 'Not in statement' : 'Not paid', '${(sum['pending'] ?? 0) + (sum['part_paid'] ?? 0)} · ${_m(sum['not_in_statement_amount'])}'),
                            _kv('Pending total', _m(sum['pending_amount']), color: Colors.red.shade800),
                            if (stmt) _kv('TDS (paid inv.)', _m(sum['tds'])),
                            if (stmt) _kv('Debit notes (paid inv.)', _m(sum['debit_notes'])),
                            if (stmt && (sum['other_diff'] ?? 0) != 0) _kv('Booking / rate difference', _m(sum['other_diff'])),
                          ]),
                        ]),
                      ),
                    ),
                    Wrap(spacing: 6, children: [
                      for (final f in const [
                        ['open', 'Pending'],
                        ['booked', 'Booked, not paid'],
                        ['paid', 'Paid'],
                        ['check', 'To check'],
                        ['all', 'All'],
                      ])
                        if (f[0] != 'booked' || stmt)
                          ChoiceChip(label: Text(f[1]), selected: _filter == f[0], onSelected: (_) => setState(() => _filter = f[0])),
                    ]),
                    TextField(
                      decoration: const InputDecoration(prefixIcon: Icon(Icons.search), hintText: 'Invoice no. / Party PO', isDense: true),
                      onChanged: (v) => setState(() => _q = v.trim().toLowerCase()),
                    ),
                    const SizedBox(height: 6),
                    if (shown.isEmpty) const Padding(padding: EdgeInsets.all(16), child: Text('No invoices here.')),
                    for (final i in shown) _invoiceTile(i, stmt),
                    if (unmatched.isNotEmpty) ...[
                      const SizedBox(height: 12),
                      Text('In the client statement but not found in the Sales Report (${unmatched.length})',
                          style: const TextStyle(fontWeight: FontWeight.w700)),
                      const Text('Usually invoices older than the uploaded Sales Reports. Tap one to match it to our invoice by hand.',
                          style: TextStyle(fontSize: 11)),
                      for (final u in unmatched)
                        ListTile(
                          dense: true,
                          title: Text('${u['doc_ref']} · ${u['types']}', style: const TextStyle(fontSize: 12, fontWeight: FontWeight.w600)),
                          subtitle: Text(
                              '${_dd(u['date'])} · client amount ${_m2(u['client_amount'])} · debit notes ${_m2(u['debit_notes'])}'
                              '${u['paid'] == true ? ' · paid ${_m2(u['received'])} on ${_dd(u['paid_on'])}' : ' · not paid'}',
                              style: const TextStyle(fontSize: 11)),
                          onTap: () => _link('${u['doc_ref']}'),
                        ),
                    ],
                    if (checks.isNotEmpty) ...[
                      const SizedBox(height: 12),
                      const Text('Payments in the statement vs bank', style: TextStyle(fontWeight: FontWeight.w700)),
                      for (final g in checks)
                        ListTile(
                          dense: true,
                          leading: Icon(g['in_bank'] == true ? Icons.check_circle : Icons.help_outline,
                              color: g['in_bank'] == true ? Colors.green : Colors.orange, size: 20),
                          title: Text('${_dd(g['date'])} · ${_m2(g['amount'])}', style: const TextStyle(fontSize: 12)),
                          subtitle: Text(
                              'UTR ${g['utr']} · ${g['bank_amount'] == null ? 'not in the uploaded bank statements' : 'bank ${_m2(g['bank_amount'])} on ${_dd(g['bank_date'])}'}',
                              style: const TextStyle(fontSize: 11)),
                        ),
                    ],
                  ]),
                ),
    );
  }

  Widget _kv(String k, String v, {Color? color}) => Column(crossAxisAlignment: CrossAxisAlignment.start, mainAxisSize: MainAxisSize.min, children: [
        Text(k, style: TextStyle(fontSize: 11, color: Colors.grey.shade700)),
        Text(v, style: TextStyle(fontSize: 14, fontWeight: FontWeight.w800, color: color)),
      ]);

  Widget _invoiceTile(Map<String, dynamic> i, bool stmt) {
    final st = '${i['status']}';
    final lines = <String>[
      '${_dd(i['date'])} · ${i['party']}${'${i['party_po']}'.isNotEmpty ? ' · PO ${i['party_po']}' : ''}',
      if (st == 'paid')
        'Received ${_m2(i['received'])}${i['paid_on'] != null ? ' on ${_dd(i['paid_on'])}' : ''}'
            '${stmt ? ' · TDS ${_m2(i['tds'])} · debit notes ${_m2(i['debit_notes'])}' : ''}'
            '${((i['other_diff'] ?? 0) as num).abs() >= 1 ? ' · booking/rate diff ${_m2(i['other_diff'])}' : ''}',
      if (st == 'booked')
        'Client booked ${_m2(i['client_amount'])}${(i['debit_notes'] ?? 0) != 0 ? ' · debit notes ${_m2(i['debit_notes'])}' : ''}'
            ' · due from client ${_m2(i['due_from_client'])}',
      if (st == 'part paid') 'Received ${_m2(i['received'])} (oldest first)',
      if (i['matched_by'] != null) 'Matched by ${i['matched_by']}${i['statement_ref'] != null ? ' (${i['statement_ref']})' : ''}',
    ];
    final ref = i['statement_ref'];
    return Card(
      margin: const EdgeInsets.symmetric(vertical: 3),
      child: ListTile(
        dense: true,
        title: Row(children: [
          Expanded(child: Text('${i['invoice']} · ${_m(i['billed'])}', style: const TextStyle(fontWeight: FontWeight.w700))),
          Text(_statusName[st] ?? st, style: TextStyle(fontSize: 11, fontWeight: FontWeight.w700, color: _statusColor(st))),
        ]),
        subtitle: Text(lines.join('\n'), style: const TextStyle(fontSize: 11)),
        trailing: st == 'paid' ? null : Text(_m(i['balance']), style: TextStyle(fontWeight: FontWeight.w800, color: _statusColor(st))),
        onTap: stmt && ref != null && '${i['matched_by']}' != 'Party PO' && '${i['matched_by']}' != 'invoice no.'
            ? () => _link('$ref', current: '${i['invoice']}')
            : null,
      ),
    );
  }
}
