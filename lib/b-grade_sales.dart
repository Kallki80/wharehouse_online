import 'package:flutter/material.dart';
import 'package:intl/intl.dart';
import 'package:math_expressions/math_expressions.dart';
import 'package:http/http.dart' as http;
import 'dart:convert';

import 'api_config.dart';
import 'utils/piece_weight_prompt.dart';
import 'utils/units.dart';
import 'utils/item_tags.dart';

// API Helper Functions
Future<List<Map<String, dynamic>>> getAllPurchases() async {
  final response = await http.get(Uri.parse('$apiBaseUrl/get_all_purchases'));
  if (response.statusCode == 200) {
    try {
      final data = json.decode(response.body);
      if (data is List) {
        return data.cast<Map<String, dynamic>>();
      } else if (data is Map<String, dynamic>) {
        List<dynamic> list = data['purchases'] ?? data['data'] ?? data['all_purchases'] ?? data['results'] ?? [];
        return list.map((item) => item as Map<String, dynamic>).toList();
      }
      print('Unexpected data type, returning empty list');
      return [];
    } catch (e) {
      print('JSON parse error in getAllPurchases: $e body: ${response.body}');
      return [];
    }
  } else {
    print('getAllPurchases API error ${response.statusCode}: ${response.body}');
    return [];
  }
}




Future<List<Map<String, dynamic>>> getRecentPurchaseTags() async {
  final response = await http.get(Uri.parse('$apiBaseUrl/get_recent_purchase_tags'));

  return List<Map<String, dynamic>>.from(
    jsonDecode(response.body),
  );
}



  // Future<List<String>> getBGradeClients() async {
  //   final response = await http.get(Uri.parse('$apiBaseUrl/get_b_grade_clients'));

  //   if (response.statusCode == 200) {
  //     final data = json.decode(response.body);

  //     return (data as List)
  //         .map((e) => e['client'].toString())
  //         .toList();
  //   } else {
  //     throw Exception('Failed to load b-grade clients');
  //   }
  // }



Future<void> insertVendor(String name) async {
  final response = await http.post(
    Uri.parse('$apiBaseUrl/insert_vendor'),
    headers: {'Content-Type': 'application/json'},
    body: json.encode({'name': name}),
  );
  if (response.statusCode != 200) {
    throw Exception('Failed to insert vendor');
  }
}

Future<void> insertBGradeSale(Map<String, dynamic> data) async {
  final response = await http.post(
    Uri.parse('$apiBaseUrl/insert_b_grade_sale'),
    headers: {'Content-Type': 'application/json'},
    body: json.encode(data),
  );
  if (response.statusCode != 200) {
    throw Exception(serverMessage(response, 'Failed to insert b-grade sale'));
  }
}

Future<List<Map<String, dynamic>>> getLatestBGradeSales() async {
  final response = await http.get(Uri.parse('$apiBaseUrl/get_latest_b_grade_sales'));
  if (response.statusCode == 200) {
    return List<Map<String, dynamic>>.from(json.decode(response.body));
  } else {
    throw Exception('Failed to load latest b-grade sales');
  }
}

class BGradeSaleItem {
  String? selectedItem;
  String? selectedTag;
  List<String> availableTags = [];
  bool isOtherItem = false;
  final TextEditingController otherItemController = TextEditingController();
  final TextEditingController qtyController = TextEditingController();
  final TextEditingController rateController = TextEditingController();
  final TextEditingController pcsController = TextEditingController();
  final TextEditingController poNumberController = TextEditingController();
  String selectedUnit = 'Kg';
  double itemTotal = 0.0;
  bool loadingTags = false;
  bool tagsNotInStock = false;
  Map<String, String> poOfTag = {};
  final GlobalKey cardKey = GlobalKey();
  void dispose() {
    qtyController.dispose();
    rateController.dispose();
    pcsController.dispose();
    poNumberController.dispose();
    otherItemController.dispose();
  }
}


class Page3 extends StatefulWidget {
  const Page3({super.key});
  @override
  State<Page3> createState() => _Page3State();
}

class _Page3State extends State<Page3> {
  final _formKey = GlobalKey<FormState>();
  // String? _selectedClient;
  // bool _isOtherClient = false;
  // final TextEditingController _otherClientController = TextEditingController();
  final TextEditingController _clientController = TextEditingController();
  DateTime? _selectedDate;
  TimeOfDay? _selectedTime;
  List<BGradeSaleItem> _saleItems = [];
  
  // final List<String> _predefinedClients = [
  //   "bittu", "swaraj", "monu", "raju", "hari", 
  //   "kailash", "kamlash", "vipin", "prashant", "pawan", 
  //   "walk in customers"
  // ];
  
  // List<String> _clients = [];
  List<String> _stockItems = [];
  List<Map<String, dynamic>> _allPurchaseData = [];
  final List<String> _units = ["Kg", "g", "pcs", "L", "ml"];
  bool _isLoading = true;
  bool _shownOnce = false;
  double _grandTotal = 0.0;
  // Payment fields
  String _paymentStatus = 'Unpaid';
  String? _selectedMode;
  final _amountPaidController = TextEditingController();
  double _amountDue = 0.0;

  @override
  void initState() {
    super.initState();
    _loadInitialData().then((_) {
      if (mounted) {
        _addNewItem();
      }
    });
    _amountPaidController.addListener(_calculateAmountDue);
  }

  Future<List<String>> getStockItems() async {
    print("getStockItems CALLED");
    final response = await http.get(
      Uri.parse('$baseUrl/get_stock_items'),
    );
    print("RAW RESPONSE => ${response.body}");
    if (response.statusCode == 200) {
      final data = jsonDecode(response.body);
      print("DECODED DATA => $data");
      return List<String>.from(data['items']);
    }
    throw Exception('Failed to load stock items');
  }

  Future<void> _loadInitialData() async {
    if (!mounted) return;
    setState(() => _isLoading = true);
    try {
      // final purchases = await getAllPurchases();
      // final dbClients = await getBGradeClients();

      // final uniqueItems = purchases
      //     .where((p) => (p['item'] != null))
      //     .map((p) => p['item']?.toString().trim())
      //     .where((s) => s != null && s.isNotEmpty)
      //     .cast<String>()
      //     .toSet();
      // final purchases = await getAllPurchases();
      final purchases = await getRecentPurchaseTags();
      final stockItems = await getStockItems();
      // final dbClients = await getBGradeClients();
      print("Stock Items: $stockItems");
      if (!mounted) return;
      // setState(() {
      //   _clients = ["Other", ..._predefinedClients, ...dbClients];
      //   _stockItems = stockItems.toList()..sort();
      //   _allPurchaseData = purchases;
      //   _isLoading = false;
      // });
      setState(() {
        // _clients = ["Other", ..._predefinedClients, ...dbClients];
        _stockItems = stockItems;
        _allPurchaseData = purchases;
        // print("_stockItems => $_stockItems");
        _isLoading = false;
      });
    } catch (e) {
      if (!mounted) return;
      setState(() {
        // _clients = ["Other", ..._predefinedClients];
        _stockItems = [];
        _allPurchaseData = [];
        _isLoading = false;
        print("ERROR OCCURRED => $e");
      });
      if (context.mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(
            content: Text('Failed to load data: $e. Using fallback. Check console.'),
            backgroundColor: Colors.orange,
            duration: const Duration(seconds: 4),
          ),
        );
      }
    }
  }

  void _addNewItem({bool scroll = false}) {
    final newItem = BGradeSaleItem();
    newItem.qtyController.addListener(_calculateTotals);
    newItem.rateController.addListener(_calculateTotals);
    setState(() {
      _saleItems.add(newItem);
    });
    if (scroll) scrollIntoViewLater(newItem.cardKey);
  }

  /// Tags of the item that can be in stock (+ PO of each tag) from the server.
  Future<void> _loadTags(BGradeSaleItem item) async {
    final name = item.selectedItem;
    if (name == null || name.isEmpty || item.isOtherItem) return;
    setState(() => item.loadingTags = true);
    final t = await loadItemTags(name, date: _selectedDate);
    if (!mounted || item.selectedItem != name) return;
    setState(() {
      item.loadingTags = false;
      if (t.tags.isNotEmpty || item.availableTags.isEmpty) {
        item.availableTags = t.tags;
        item.tagsNotInStock = t.notInStock;
      }
      item.poOfTag = t.poOfTag;
      if (item.selectedTag != null && !item.availableTags.contains(item.selectedTag)) item.selectedTag = null;
      if (item.selectedTag == null && item.availableTags.length == 1) item.selectedTag = item.availableTags.first;
      final tag = item.selectedTag;
      if (tag != null && item.poNumberController.text.isEmpty) item.poNumberController.text = t.poOfTag[tag] ?? '';
    });
  }

  void _removeItem(int index) {
    if (_saleItems.length > 1) {
      _saleItems[index].dispose();
      setState(() {
        _saleItems.removeAt(index);
        _calculateTotals();
      });
    }
  }

  double _evaluateExpression(String expression) {
    if (expression.trim().isEmpty) return 0.0;
    String sanitized = expression.replaceAll('x', '*').replaceAll('X', '*');
    if (sanitized.endsWith('+') || sanitized.endsWith('-') || sanitized.endsWith('*') || sanitized.endsWith('/')) {
      sanitized = sanitized.substring(0, sanitized.length - 1);
    }
    try {
      Parser p = Parser();
      Expression exp = p.parse(sanitized);
      ContextModel cm = ContextModel();
      return exp.evaluate(EvaluationType.REAL, cm);
    } catch (e) {
      return 0.0;
    }
  }

  void _calculateTotals() {
    double total = 0.0;
    for (var item in _saleItems) {
      final qty = _evaluateExpression(item.qtyController.text);
      final rate = _evaluateExpression(item.rateController.text);
      // rate is per kg: 500 g = 0.5 kg
      item.itemTotal = qtyForRate(qty, item.selectedUnit) * rate;
      total += item.itemTotal;
    }
    setState(() {
      _grandTotal = total;
      _calculateAmountDue();
    });
  }

  void _calculateAmountDue() {
    if (_paymentStatus == 'Partial Paid') {
      double paid = double.tryParse(_amountPaidController.text) ?? 0.0;
      setState(() {
        _amountDue = _grandTotal - paid;
      });
    } else if (_paymentStatus == 'Paid') {
      setState(() => _amountDue = 0.0);
    } else {
      setState(() => _amountDue = _grandTotal);
    }
  }

  void _onItemChanged(BGradeSaleItem item, String? itemName) {
    setState(() {
      // Reset common fields
      item.selectedTag = null;
      item.poNumberController.clear();
      item.availableTags = [];
      if (itemName == null || itemName.isEmpty) {
        item.selectedItem = null;
        item.isOtherItem = false;
        return;
      }
      if (itemName == 'Other') {
        item.isOtherItem = true;
        item.selectedItem = null;
        item.otherItemController.clear();
        return;
      }
      // Normal case
      item.isOtherItem = false;
      item.selectedItem = itemName;
      final normalizedSelectedItem = itemName.toString().trim().toLowerCase();
      // DEBUG (temporary): identify why tags/PO are not auto-filling
      debugPrint('[BGradeSales] Selected item: "$itemName" normalized: "$normalizedSelectedItem"');
      debugPrint('[BGradeSales] allPurchaseData length: ${_allPurchaseData.length}');
      for (var p in _allPurchaseData) {
        debugPrint("DB ITEM => '${p['item']}'");
      }
      final itemPurchases = _allPurchaseData
          .where((p) => (p['item']?.toString().trim().toLowerCase() ?? '') == normalizedSelectedItem)
          .toList();
      debugPrint('[BGradeSales] matched purchases for item: ${itemPurchases.length}');
      if (itemPurchases.isNotEmpty) {
        final first = itemPurchases.first;
        debugPrint('[BGradeSales] first matched record keys: ${first.keys.toList()}');
        debugPrint('[BGradeSales] first matched record item: ${first['item']} item_tag: ${first['item_tag']} po_number: ${first['po_number']}');
      }
      item.availableTags = itemPurchases
          .map((p) => p['item_tag']?.toString().trim())
          .where((tag) => tag != null && tag.isNotEmpty)
          .cast<String>()
          .toSet()
          .toList();
      debugPrint('[BGradeSales] availableTags: ${item.availableTags}');
      if (item.availableTags.isNotEmpty && item.availableTags.length == 1) {
        _onTagChanged(item, item.availableTags.first);
      }
    });
    Future.microtask(() => _loadTags(item));
  }

  void _onTagChanged(BGradeSaleItem item, String? tag) {
    setState(() {
      item.selectedTag = tag;
      if (tag != null && item.selectedItem != null) {
        final normalizedSelectedItem = item.selectedItem?.toString().trim().toLowerCase();
        final normalizedTag = tag.toString().trim();
        final match = _allPurchaseData.where((p) {
          final pItem = p['item']?.toString().trim().toLowerCase();
          final pTag = p['item_tag']?.toString().trim();
          return pItem == normalizedSelectedItem && pTag == normalizedTag;
        }).cast<Map<String, dynamic>>().toList().cast<Map<String, dynamic>>().firstWhere(
              (p) => true,
              orElse: () => <String, dynamic>{},
            );
        if (match.isNotEmpty) {
          item.poNumberController.text = match['po_number']?.toString() ?? '';
        } else {
          item.poNumberController.text = item.poOfTag[tag] ?? '';
        }
      }
    });
  }

  @override
  void dispose() {
    _clientController.dispose();
    _amountPaidController.dispose();
    for (var item in _saleItems) {
      item.dispose();
    }
    super.dispose();
  }

  // void _handleSubmit() async {
  //   final isFormValid = _formKey.currentState!.validate();
  //   final isDateSelected = _selectedDate != null && _selectedTime != null;

  //   if (!isFormValid || !isDateSelected || _selectedClient == null) {
  //     ScaffoldMessenger.of(context).showSnackBar(const SnackBar(
  //       content: Text("Please fill all required fields and select client/date/time"),
  //       backgroundColor: Colors.redAccent,
  //     ));
  //     return;
  //   }

  //   final String formattedTime = _selectedTime!.format(context);
  //   String finalClient = _selectedClient!;
  //   if (_isOtherClient) {
  //     finalClient = _otherClientController.text;
  //     await insertVendor(finalClient);
  //   }

  //   double totalPaid = double.tryParse(_amountPaidController.text) ?? 0.0;
  //   if (_paymentStatus == 'Paid') totalPaid = _grandTotal;

  //   for (var item in _saleItems) {
  //     final double? pcsValue = item.pcsController.text.isNotEmpty
  //         ? _evaluateExpression(item.pcsController.text)
  //         : null;

  //     double itemPaidShare = 0.0;
  //     double itemDueShare = item.itemTotal;
  //     if (_grandTotal > 0) {
  //       itemPaidShare = (item.itemTotal / _grandTotal) * totalPaid;
  //       itemDueShare = item.itemTotal - itemPaidShare;
  //     }

  //     final String itemNameToSave = item.isOtherItem
  //         ? item.otherItemController.text.trim()
  //         : (item.selectedItem ?? '').trim();

  //     Map<String, dynamic> dataToSave = {
  //       'item': itemNameToSave,
  //       'clint': finalClient,
  //       'quantity': _evaluateExpression(item.qtyController.text),
  //       'rate': _evaluateExpression(item.rateController.text),
  //       'unit': item.selectedUnit,
  //       'total_value': item.itemTotal,
  //       'po_number': item.poNumberController.text,
  //       'pcs': pcsValue,
  //       'ctrl_date': DateFormat('yyyy-MM-dd').format(_selectedDate!),
  //       'time': formattedTime,
  //       'item_tag': item.isOtherItem ? null : item.selectedTag,
  //       'payment_status': _paymentStatus,
  //       'mode_of_payment': _selectedMode,
  //       'amount_paid': itemPaidShare,
  //       'amount_due': itemDueShare,
  //     };


  //     await insertBGradeSale(dataToSave);
  //   }

  //   if (mounted) {
  //     ScaffoldMessenger.of(context).showSnackBar(const SnackBar(
  //       content: Text("B-Grade Sales Saved Successfully!"),
  //       backgroundColor: Colors.green,
  //     ));
  //   }

  //   _resetForm();
  //   _loadInitialData();
  // }

  void _handleSubmit() async {
    final isFormValid = _formKey.currentState!.validate();
    final isDateSelected = _selectedDate != null && _selectedTime != null;
    if (!isFormValid || !isDateSelected || _clientController.text.trim().isEmpty) {
      ScaffoldMessenger.of(context).showSnackBar(const SnackBar(
        content: Text("Please fill all required fields and select date/time/client"),
        backgroundColor: Colors.redAccent,
      ));
      return;
    }
    final String formattedTime = _selectedTime!.format(context);
    // ✅ DIRECT TEXTFIELD VALUE
    final String finalClient = _clientController.text.trim();
    double totalPaid = double.tryParse(_amountPaidController.text) ?? 0.0;
    if (_paymentStatus == 'Paid') totalPaid = _grandTotal;
    final batch = <Map<String, dynamic>>[];
    for (var item in _saleItems) {
      final double? pcsValue = item.pcsController.text.isNotEmpty
          ? _evaluateExpression(item.pcsController.text)
          : null;
      double itemPaidShare = 0.0;
      double itemDueShare = item.itemTotal;
      if (_grandTotal > 0) {
        itemPaidShare = (item.itemTotal / _grandTotal) * totalPaid;
        itemDueShare = item.itemTotal - itemPaidShare;
      }
      final String itemNameToSave = item.isOtherItem
          ? item.otherItemController.text.trim()
          : (item.selectedItem ?? '').trim();
      Map<String, dynamic> dataToSave = {
        'item': itemNameToSave,
        'clint': finalClient,   // ✅ HERE IS CLIENT
        'quantity': _evaluateExpression(item.qtyController.text),
        'rate': _evaluateExpression(item.rateController.text),
        'unit': item.selectedUnit,
        'total_value': item.itemTotal,
        'po_number': item.poNumberController.text,
        'pcs': pcsValue,
        'ctrl_date': DateFormat('yyyy-MM-dd').format(_selectedDate!),
        'time': formattedTime,
        'item_tag': item.isOtherItem ? null : item.selectedTag,
        'payment_status': _paymentStatus,
        'mode_of_payment': _selectedMode,
        'amount_paid': itemPaidShare,
        'amount_due': itemDueShare,
      };
      batch.add(dataToSave);
    }
    // entries only in pieces (no kg): average weight per piece is mandatory
    if (!await ensurePieceWeights(context, batch, _selectedDate!)) return;
    var saved = 0;
    try {
      for (final dataToSave in batch) {
        await insertBGradeSale(dataToSave);
        saved++;
      }
    } catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(SnackBar(
          content: Text('Saved $saved/${batch.length}. Not saved: ${'$e'.replaceFirst('Exception: ', '')}'),
          backgroundColor: Colors.red,
          duration: const Duration(seconds: 6),
        ));
      }
      return;
    }
    if (mounted) {
      ScaffoldMessenger.of(context).showSnackBar(const SnackBar(
        content: Text("B-Grade Sales Saved Successfully!"),
        backgroundColor: Colors.green,
      ));
    }
    _resetForm();
    _loadInitialData();
  }

  void _resetForm() {
    _formKey.currentState?.reset();
    _clientController.clear();
    _amountPaidController.clear();
    for (var item in _saleItems) {
      item.dispose();
    }
    setState(() {
      _saleItems = [];
      // _selectedClient = null;
      // _isOtherClient = false;
      _selectedDate = null;
      _selectedTime = null;
      _grandTotal = 0.0;
      _paymentStatus = 'Unpaid';
      _selectedMode = null;
      _amountDue = 0.0;
    });
    _addNewItem();
  }

  @override
  Widget build(BuildContext context) {
    if (!_isLoading) _shownOnce = true; // after the first load the form stays on screen (and where it was scrolled)
    return Scaffold(
      backgroundColor: Colors.grey.shade50,
      appBar: AppBar(
        title: const Text("B-Grade Sales Entry",
            style: TextStyle(fontWeight: FontWeight.bold, color: Colors.white, fontSize: 18)),
        flexibleSpace: Container(
          decoration: BoxDecoration(
            gradient: LinearGradient(
              colors: [Colors.teal.shade600, Colors.cyan.shade500],
              begin: Alignment.topLeft,
              end: Alignment.bottomRight,
            ),
          ),
        ),
        elevation: 4,
      ),
      body: _isLoading && !_shownOnce
          ? const Center(child: CircularProgressIndicator())
          : SingleChildScrollView(
              padding: const EdgeInsets.symmetric(horizontal: 12.0, vertical: 16.0),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  Card(
                    elevation: 8.0,
                    shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(16.0)),
                    child: Padding(
                      padding: const EdgeInsets.all(20.0),
                      child: Form(
                        key: _formKey,
                        child: Column(
                          crossAxisAlignment: CrossAxisAlignment.stretch,
                          children: [
                            _buildClientSection(),
                            const SizedBox(height: 24),
                            const Divider(thickness: 1),
                            const SizedBox(height: 12),
                            ListView.builder(
                              shrinkWrap: true,
                              physics: const NeverScrollableScrollPhysics(),
                              itemCount: _saleItems.length,
                              itemBuilder: (context, index) {
                                return _buildItemEntry(index);
                              },
                            ),
                            const SizedBox(height: 12),
                            TextButton.icon(
                              icon: const Icon(Icons.add_circle_outline, color: Colors.teal, size: 20),
                              label: const Text("Add More Items", style: TextStyle(color: Colors.teal, fontWeight: FontWeight.bold, fontSize: 13)),
                              onPressed: () => _addNewItem(scroll: true),
                            ),
                            const SizedBox(height: 24),
                            _buildSummarySection(),
                            const SizedBox(height: 24),
                            _buildPaymentSection(),
                            const SizedBox(height: 24),
                            Row(
                              children: [
                                Expanded(child: _buildDateButton()),
                                const SizedBox(width: 12),
                                Expanded(child: _buildTimeButton()),
                              ],
                            ),
                            const SizedBox(height: 30),
                            ElevatedButton.icon(
                              icon: const Icon(Icons.send_outlined, color: Colors.white, size: 20),
                              label: const Text("Submit All Sales"),
                              onPressed: _handleSubmit,
                              style: ElevatedButton.styleFrom(
                                padding: const EdgeInsets.symmetric(vertical: 16),
                                textStyle: const TextStyle(fontSize: 15, fontWeight: FontWeight.bold),
                                foregroundColor: Colors.white,
                                backgroundColor: Colors.teal.shade700,
                                shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(12)),
                                elevation: 5,
                              ),
                            ),
                          ],
                        ),
                      ),
                    ),
                  ),
                  const SizedBox(height: 24),
                  _buildSalesTable(),
                ],
              ),
            ),
    );
  }

  Widget _buildClientSection() {
    return Column(
      children: [
        // DropdownButtonFormField<String>(
        //   decoration: InputDecoration(
        //     labelText: "Select Client",
        //     labelStyle: const TextStyle(fontSize: 13),
        //     prefixIcon: Icon(Icons.person_outline, color: Colors.teal.shade300, size: 20),
        //     border: OutlineInputBorder(borderRadius: BorderRadius.circular(12)),
        //     filled: true,
        //     fillColor: Colors.grey.shade50,
        //   ),
        //   style: const TextStyle(fontSize: 13, color: Colors.black),
        //   isExpanded: true,
        //   initialValue: _selectedClient,
        //   items: ["Other", ..._predefinedClients].map((c) => DropdownMenuItem(value: c, child: Text(c, overflow: TextOverflow.ellipsis, style: const TextStyle(fontSize: 13)))).toList(),
        //   onChanged: (val) {
        //     setState(() {
        //       _selectedClient = val;
        //       _isOtherClient = (val == "Other");
        //     });
        //   },
        //   validator: (val) => val == null ? "Please select client" : null,
        // ),
        // if (_isOtherClient)
        //   Padding(
        //     padding: const EdgeInsets.only(top: 16.0),
        //     child: TextFormField(
        //       controller: _otherClientController,
        //       style: const TextStyle(fontSize: 13),
        //       decoration: InputDecoration(
        //         labelText: "Enter New Client Name",
        //         labelStyle: const TextStyle(fontSize: 13),
        //         prefixIcon: Icon(Icons.edit_note_outlined, color: Colors.orange.shade300, size: 20),
        //         border: OutlineInputBorder(borderRadius: BorderRadius.circular(12)),
        //         filled: true,
        //         fillColor: Colors.grey.shade50,
        //       ),
        //       validator: (val) => (_isOtherClient && (val == null || val.isEmpty)) ? "Please enter client name" : null,
        //     ),
        //   ),
        TextFormField(
          controller: _clientController,
          style: const TextStyle(fontSize: 13),
          decoration: InputDecoration(
            labelText: "Enter Client Name",
            labelStyle: const TextStyle(fontSize: 13),
            prefixIcon: Icon(
              Icons.person_outline,
              color: Colors.teal,
              size: 20,
            ),
            border: OutlineInputBorder(
              borderRadius: BorderRadius.circular(12),
            ),
            filled: true,
            fillColor: Colors.grey.shade50,
          ),
          validator: (val) =>
              (val == null || val.trim().isEmpty)
                  ? "Please enter client name"
                  : null,
        ),
      ],
    );
  }

  Widget _buildItemEntry(int index) {
    final item = _saleItems[index];
    return Container(
      key: item.cardKey,
      margin: const EdgeInsets.symmetric(vertical: 8),
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(
        border: Border.all(color: Colors.grey.shade300),
        borderRadius: BorderRadius.circular(12),
      ),
      child: Column(
        children: [
          Row(
            mainAxisAlignment: MainAxisAlignment.spaceBetween,
            children: [
              Text("Item #${index + 1}", style: const TextStyle(fontWeight: FontWeight.bold, color: Colors.teal, fontSize: 14)),
              if (_saleItems.length > 1)
                IconButton(
                  icon: const Icon(Icons.remove_circle_outline, color: Colors.red, size: 20),
                  onPressed: () => _removeItem(index),
                ),
            ],
          ),
          const Divider(),
          DropdownButtonFormField<String>(
            decoration: InputDecoration(
              labelText: "Select Item",
              labelStyle: const TextStyle(fontSize: 13),
              prefixIcon: Icon(Icons.inventory_2_outlined, color: Colors.teal.shade300, size: 20),
              border: OutlineInputBorder(borderRadius: BorderRadius.circular(12)),
              filled: true,
              fillColor: Colors.grey.shade50,
            ),
            style: const TextStyle(fontSize: 13, color: Colors.black),
            isExpanded: true,
            initialValue: item.isOtherItem ? 'Other' : item.selectedItem,
            items: [..._stockItems,].map((i) => DropdownMenuItem(
                  value: i,
                  child: Text(
                    i,
                    overflow: TextOverflow.ellipsis,
                    style: const TextStyle(fontSize: 13),
                  ),
                )).toList(),
            onChanged: (val) => _onItemChanged(item, val),
            validator: (val) => (val == null || val.isEmpty) ? "Select item" : null,
          ),
          const SizedBox(height: 18),
          // if (item.isOtherItem) ...[
          //   TextFormField(
          //     controller: item.otherItemController,
          //     style: const TextStyle(fontSize: 13),
          //     decoration: InputDecoration(
          //       labelText: "Enter Other Item Name",
          //       labelStyle: const TextStyle(fontSize: 13),
          //       prefixIcon: Icon(Icons.edit_note_outlined, color: Colors.orange.shade300, size: 20),
          //       border: OutlineInputBorder(borderRadius: BorderRadius.circular(12)),
          //       filled: true,
          //       fillColor: Colors.grey.shade50,
          //     ),
          //     validator: (val) => (val == null || val.trim().isEmpty) ? "Please enter item name" : null,
          //   ),
          //   const SizedBox(height: 18),
          // ],
          if (!item.isOtherItem)
            TagPickerField(
              keySeed: '${identityHashCode(item)}',
              tags: item.availableTags,
              value: item.selectedTag,
              itemChosen: item.selectedItem != null,
              loading: item.loadingTags,
              notInStock: item.tagsNotInStock,
              color: Colors.orange.shade300,
              onChanged: (val) => _onTagChanged(item, val),
            ),
          const SizedBox(height: 18),
          TextFormField(
            controller: item.poNumberController,
            style: const TextStyle(fontSize: 13),
            decoration: InputDecoration(
              labelText: "PO Number",
              labelStyle: const TextStyle(fontSize: 13),
              prefixIcon: Icon(Icons.receipt_long_outlined, color: Colors.teal.shade300, size: 20),
              border: OutlineInputBorder(borderRadius: BorderRadius.circular(12)),
              filled: true,
              fillColor: Colors.grey.shade50,
            ),
            readOnly: true,
          ),
          const SizedBox(height: 18),
          _buildQuantityField(item),
          const SizedBox(height: 18),
          _buildRateField(item),
          const SizedBox(height: 18),
          _buildExpressionField(
            controller: item.pcsController,
            label: "Pcs (Optional)",
            icon: Icons.numbers,
            isOptional: true,
          ),
          const SizedBox(height: 12),
          Text("Item Total: ₹ ${item.itemTotal.toStringAsFixed(2)}",
            style: const TextStyle(fontWeight: FontWeight.bold, color: Colors.teal, fontSize: 13)),
        ],
      ),
    );
  }

  Widget _buildPaymentSection() {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        const Text("Payment Details", style: TextStyle(fontSize: 16, fontWeight: FontWeight.bold, color: Colors.indigo)),
        const SizedBox(height: 12),
        DropdownButtonFormField<String>(
          initialValue: _paymentStatus,
          decoration: InputDecoration(
            labelText: "Payment Status",
            labelStyle: const TextStyle(fontSize: 13),
            prefixIcon: const Icon(Icons.payments_outlined, color: Colors.indigo, size: 20),
            border: OutlineInputBorder(borderRadius: BorderRadius.circular(12)),
          ),
          style: const TextStyle(fontSize: 13, color: Colors.black),
          items: ['Paid', 'Unpaid', 'Partial Paid'].map((s) => DropdownMenuItem(value: s, child: Text(s, style: const TextStyle(fontSize: 13)))).toList(),
          onChanged: (val) {
            setState(() {
              _paymentStatus = val!;
              if (_paymentStatus == 'Unpaid') {
                _selectedMode = null;
                _amountPaidController.clear();
              }
              _calculateAmountDue();
            });
          },
        ),
        if (_paymentStatus != 'Unpaid') ...[
          const SizedBox(height: 18),
          DropdownButtonFormField<String>(
            initialValue: _selectedMode,
            decoration: InputDecoration(
              labelText: "Mode of Payment",
              labelStyle: const TextStyle(fontSize: 13),
              prefixIcon: const Icon(Icons.account_balance_wallet_outlined, color: Colors.indigo, size: 20),
              border: OutlineInputBorder(borderRadius: BorderRadius.circular(12)),
            ),
            style: const TextStyle(fontSize: 13, color: Colors.black),
            items: ['Online', 'Cash', 'Imprest'].map((m) => DropdownMenuItem(value: m, child: Text(m, style: const TextStyle(fontSize: 13)))).toList(),
            onChanged: (val) => setState(() => _selectedMode = val),
            validator: (val) => (_paymentStatus != 'Unpaid' && val == null) ? "Select mode" : null,
          ),
        ],
        if (_paymentStatus == 'Partial Paid') ...[
          const SizedBox(height: 18),
          TextFormField(
            controller: _amountPaidController,
            style: const TextStyle(fontSize: 13),
            decoration: InputDecoration(
              labelText: "Amount Paid",
              labelStyle: const TextStyle(fontSize: 13),
              prefixIcon: const Icon(Icons.attach_money, color: Colors.indigo, size: 20),
              border: OutlineInputBorder(borderRadius: BorderRadius.circular(12)),
            ),
            keyboardType: TextInputType.number,
            validator: (val) => (_paymentStatus == 'Partial Paid' && (val == null || val.isEmpty)) ? "Enter amount" : null,
          ),
          const SizedBox(height: 12),
          Text("Remaining Due: ₹ ${_amountDue.toStringAsFixed(2)}", style: const TextStyle(color: Colors.red, fontWeight: FontWeight.bold, fontSize: 13)),
        ],
      ],
    );
  }

  Widget _buildQuantityField(BGradeSaleItem item) {
    return TextFormField(
      controller: item.qtyController,
      style: const TextStyle(fontSize: 13),
      decoration: InputDecoration(
        labelText: "Quantity",
        labelStyle: const TextStyle(fontSize: 13),
        prefixIcon: Icon(Icons.format_list_numbered, color: Colors.teal.shade300, size: 20),
        border: OutlineInputBorder(borderRadius: BorderRadius.circular(12)),
        filled: true,
        fillColor: Colors.grey.shade50,
        suffixIcon: DropdownButtonHideUnderline(
          child: Padding(
            padding: const EdgeInsets.only(right: 8.0),
            child: DropdownButton<String>(
              value: item.selectedUnit,
              items: _units.map((u) => DropdownMenuItem(value: u, child: Text(u, style: const TextStyle(fontSize: 12)))).toList(),
              onChanged: (val) {
                setState(() => item.selectedUnit = val!);
                _calculateTotals(); // the amount changes with the unit (g / kg)
              },
            ),
          ),
        ),
      ),
      validator: (val) {
        if (val == null || val.isEmpty) return "Required";
        try {
          String sanitized = val.replaceAll('x', '*').replaceAll('X', '*').trim();
          if (sanitized.endsWith('+') || sanitized.endsWith('-') || sanitized.endsWith('*') || sanitized.endsWith('/')) {
            sanitized = sanitized.substring(0, sanitized.length - 1);
          }
          Parser().parse(sanitized);
        } catch (e) {
          return 'Invalid';
        }
        return null;
      },
    );
  }

  Widget _buildRateField(BGradeSaleItem item) {
    return _buildExpressionField(
      controller: item.rateController,
      label: "Rate",
      icon: Icons.price_change_outlined,
    );
  }

  Widget _buildExpressionField({
    required TextEditingController controller,
    required String label,
    required IconData icon,
    bool isOptional = false,
  }) {
    return TextFormField(
      controller: controller,
      style: const TextStyle(fontSize: 13),
      decoration: InputDecoration(
        labelText: label,
        labelStyle: const TextStyle(fontSize: 13),
        prefixIcon: Icon(icon, color: Colors.teal.shade300, size: 20),
        border: OutlineInputBorder(borderRadius: BorderRadius.circular(12)),
        filled: true,
        fillColor: Colors.grey.shade50,
      ),
      validator: (val) {
        if (val == null || val.isEmpty) return isOptional ? null : 'Required';
        try {
          String sanitized = val.replaceAll('x', '*').replaceAll('X', '*').trim();
          if (sanitized.endsWith('+') || sanitized.endsWith('-') || sanitized.endsWith('*') || sanitized.endsWith('/')) {
            sanitized = sanitized.substring(0, sanitized.length - 1);
          }
          Parser().parse(sanitized);
        } catch (e) {
          return 'Invalid';
        }
        return null;
      },
    );
  }

  Widget _buildSummarySection() {
    return Container(
      padding: const EdgeInsets.all(16),
      decoration: BoxDecoration(
        color: Colors.teal.withValues(alpha: 0.1),
        borderRadius: BorderRadius.circular(12),
        border: Border.all(color: Colors.teal.shade200),
      ),
      child: Row(
        mainAxisAlignment: MainAxisAlignment.spaceBetween,
        children: [
          const Text("Grand Total Value:", style: TextStyle(fontSize: 14, fontWeight: FontWeight.bold)),
          Text("₹ ${_grandTotal.toStringAsFixed(2)}", 
            style: TextStyle(fontSize: 18, fontWeight: FontWeight.bold, color: Colors.teal.shade800)),
        ],
      ),
    );
  }

  Widget _buildDateButton() {
    return OutlinedButton.icon(
      icon: const Icon(Icons.calendar_today, color: Colors.teal, size: 18),
      label: Text(_selectedDate == null ? "Ctrl Date" : DateFormat('dd-MM-yy').format(_selectedDate!), style: const TextStyle(fontSize: 13)),
      onPressed: () async {
        final date = await showDatePicker(context: context, initialDate: DateTime.now(), firstDate: DateTime(2000), lastDate: DateTime(2100));
        if (date != null) setState(() => _selectedDate = date);
      },
      style: OutlinedButton.styleFrom(padding: const EdgeInsets.symmetric(vertical: 16), shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(12))),
    );
  }

  Widget _buildTimeButton() {
    return OutlinedButton.icon(
      icon: const Icon(Icons.access_time, color: Colors.teal, size: 18),
      label: Text(_selectedTime == null ? "Select Time" : _selectedTime!.format(context), style: const TextStyle(fontSize: 13)),
      onPressed: () async {
        final time = await showTimePicker(context: context, initialTime: TimeOfDay.now());
        if (time != null) setState(() => _selectedTime = time);
      },
      style: OutlinedButton.styleFrom(padding: const EdgeInsets.symmetric(vertical: 16), shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(12))),
    );
  }

  Widget _buildStackedText(List<Map<String, dynamic>> items, String Function(Map<String, dynamic>) mapper) {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      mainAxisSize: MainAxisSize.min,
      children: items.map((i) => Padding(padding: const EdgeInsets.symmetric(vertical: 2.0), child: Text(mapper(i), style: const TextStyle(fontSize: 9)))).toList(),
    );
  }

  Widget _buildSalesTable() {
    return Card(
      elevation: 4.0,
      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(12.0)),
      clipBehavior: Clip.antiAlias,
      child: FutureBuilder<List<Map<String, dynamic>>>(
        future: getLatestBGradeSales(),
        builder: (context, snapshot) {
          if (snapshot.connectionState == ConnectionState.waiting) {
            return const Center(child: Padding(padding: EdgeInsets.all(32.0), child: CircularProgressIndicator()));
          }
          if (snapshot.hasError) {
            return Padding(padding: const EdgeInsets.all(16.0), child: Text("Error: ${snapshot.error}", style: const TextStyle(fontSize: 12)));
          }
          if (!snapshot.hasData || snapshot.data!.isEmpty) {
            return const Center(child: Padding(padding: EdgeInsets.all(16.0), child: Text("No b-grade sales records found.", style: TextStyle(fontSize: 12))));
          }
          final sales = snapshot.data!;
          Map<String, List<Map<String, dynamic>>> grouped = {};
          for (var row in sales) {
            // Grouping should be per (same client + same ctrl_date + same time)
            // PO number different ho to bhi same submit group me ek saath hi aana chahiye.
            String key = "${row['clint']}_${row['ctrl_date'] ?? row['date']}_${row['time']}";
            grouped.putIfAbsent(key, () => []).add(row);
          }
          const headerStyle = TextStyle(fontWeight: FontWeight.bold, fontSize: 10);
          const cellStyle = TextStyle(fontSize: 9);
          return SingleChildScrollView(
            scrollDirection: Axis.horizontal,
            child: DataTable(
              dataRowMinHeight: 30,
              dataRowMaxHeight: double.infinity,
              headingRowColor: WidgetStateProperty.all(Colors.teal.shade100),
              columns: const [
                DataColumn(label: Text('PO Num', style: headerStyle)),
                DataColumn(label: Text('Status', style: headerStyle)),
                DataColumn(label: Text('Client', style: headerStyle)),
                DataColumn(label: Text('Item', style: headerStyle)),
                DataColumn(label: Text('Qty', style: headerStyle)),
                DataColumn(label: Text('Total', style: headerStyle)),
                DataColumn(label: Text('Paid', style: headerStyle)),
                DataColumn(label: Text('Due', style: headerStyle)),
                DataColumn(label: Text('Ctrl Date', style: headerStyle)),
              ],
              rows: grouped.entries.map((entry) {
                final items = entry.value;
                final first = items.first;
                double totalSubValue = items.fold(0, (sum, i) => sum + (i['total_value'] as num).toDouble());
                double totalSubPaid = items.fold(0, (sum, i) => sum + (i['amount_paid'] as num? ?? 0).toDouble());
                double totalSubDue = items.fold(0, (sum, i) => sum + (i['amount_due'] as num? ?? 0).toDouble());
                return DataRow(cells: [
                  DataCell(Text(first['po_number']?.toString() ?? '', style: cellStyle)),
                  DataCell(Text(first['payment_status'] ?? 'Unpaid',
                    style: TextStyle(fontSize: 9, fontWeight: FontWeight.bold,
                      color: first['payment_status'] == 'Paid' ? Colors.green : (first['payment_status'] == 'Partial Paid' ? Colors.orange : Colors.red)))),
                  DataCell(Text(first['clint']?.toString() ?? '', style: cellStyle)),
                  DataCell(_buildStackedText(items, (i) => i['item']?.toString() ?? '')),
                  DataCell(_buildStackedText(items, (i) => '${i['quantity']} ${i['unit']}')),
                  DataCell(Text(totalSubValue.toStringAsFixed(2), style: cellStyle)),
                  DataCell(Text(totalSubPaid.toStringAsFixed(2), style: const TextStyle(fontSize: 9, color: Colors.green))),
                  DataCell(Text(totalSubDue.toStringAsFixed(2), style: const TextStyle(fontSize: 9, color: Colors.red))),
                  DataCell(Text(_formatDate((first['ctrl_date'] ?? first['date']) as String?), style: cellStyle)),
                ]);
              }).toList(),
            ),
          );
        },
      ),
    );
  }
  String _formatDate(String? s) { if (s == null || s.isEmpty) return ''; try { return DateFormat('dd-MM-yy').format(DateTime.parse(s)); } catch (e) { return s; } }
}
