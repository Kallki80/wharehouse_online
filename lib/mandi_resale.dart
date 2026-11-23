import 'package:flutter/material.dart';
import 'package:intl/intl.dart';
import 'package:math_expressions/math_expressions.dart';
import 'package:http/http.dart' as http;
import 'dart:convert';

import 'api_config.dart';
import 'utils/piece_weight_prompt.dart';
import 'utils/item_tags.dart';

class MandiResaleItem {
  String? selectedItem;
  String selectedUnit = 'Kg';
  final TextEditingController qtyController = TextEditingController();
  final TextEditingController pcsController = TextEditingController();
  final TextEditingController tagController = TextEditingController();
  final TextEditingController rateController = TextEditingController(); // optional, can be filled later
  bool isOtherItem = false;
  final TextEditingController otherItemController = TextEditingController();
  List<String> availableTags = [];
  bool loadingTags = false;
  bool tagsNotInStock = false;
  final GlobalKey cardKey = GlobalKey();

  void dispose() {
    qtyController.dispose();
    pcsController.dispose();
    tagController.dispose();
    rateController.dispose();
    otherItemController.dispose();
  }
}

class MandiResale extends StatefulWidget {
  const MandiResale({super.key});

  @override
  State<MandiResale> createState() => _MandiResaleState();
}

class _MandiResaleState extends State<MandiResale> {
  final _formKey = GlobalKey<FormState>();

  DateTime? _selectedDate;

  List<MandiResaleItem> resaleItems = [];
  List<String> _items = [];
  final List<String> units = ["Kg", "g", "pcs", "L", "ml"];
  bool _isLoading = true;
  bool _shownOnce = false;
  Future<List<Map<String, dynamic>>>? _latestMandiResales;

  @override
  void initState() {
    super.initState();
    _selectedDate = DateTime.now();
    _loadInitialData().then((_) {
      if (mounted) {
        _addNewItem();
      }
    });
  }

  Future<void> _loadInitialData() async {
    if (!mounted) return;
    setState(() => _isLoading = true);
    try {
      final response = await http.get(Uri.parse('$apiBaseUrl/get_purchased_items'));
      if (response.statusCode == 200 && mounted) {
        List<String> dbItems = List<String>.from(json.decode(response.body));
        setState(() {
          _items = [...dbItems];
          _latestMandiResales = http.get(Uri.parse('$apiBaseUrl/get_latest_mandi_resales')).then((res) {
            if (res.statusCode == 200) {
              return List<Map<String, dynamic>>.from(json.decode(res.body));
            } else {
              return [];
            }
          });
          _isLoading = false;
        });
      } else {
        if (mounted) setState(() => _isLoading = false);
      }
    } catch (e) {
      if (mounted) setState(() => _isLoading = false);
    }
  }

  @override
  void dispose() {
    for (var item in resaleItems) {
      item.dispose();
    }
    super.dispose();
  }

  void _addNewItem({bool scroll = false}) {
    final it = MandiResaleItem();
    setState(() {
      resaleItems.add(it);
    });
    if (scroll) scrollIntoViewLater(it.cardKey);
  }

  void _removeItem(int index) {
    if (resaleItems.length > 1) {
      final item = resaleItems.removeAt(index);
      item.dispose();
      setState(() {});
    }
  }

  double _evaluateExpression(String expression) {
    if (expression.trim().isEmpty) return 0.0;
    String sanitizedExpression = expression.replaceAll('x', '*').replaceAll('X', '*');
    if (sanitizedExpression.endsWith('+') || sanitizedExpression.endsWith('-') || sanitizedExpression.endsWith('*') || sanitizedExpression.endsWith('/')) {
      sanitizedExpression = sanitizedExpression.substring(0, sanitizedExpression.length - 1);
    }
    try {
      Parser p = Parser();
      Expression exp = p.parse(sanitizedExpression);
      ContextModel cm = ContextModel();
      return exp.evaluate(EvaluationType.REAL, cm);
    } catch (e) {
      return 0.0;
    }
  }

  void _submitForm() async {
    if (!_formKey.currentState!.validate()) {
      ScaffoldMessenger.of(context).showSnackBar(const SnackBar(content: Text('Please fill all required fields.'), backgroundColor: Colors.redAccent));
      return;
    }

    setState(() => _isLoading = true);
    // final String formattedDate = DateFormat('yyyy-MM-dd').format(DateTime.now());

    if (_selectedDate == null) {
      ScaffoldMessenger.of(context).showSnackBar(
        const SnackBar(
          content: Text('Please select date'),
        ),
      );
      return;
    }

    final String formattedDate =
        DateFormat('yyyy-MM-dd').format(_selectedDate!);

    final String formattedTime = DateFormat('hh:mm a').format(DateTime.now());

    try {
      final batch = <Map<String, dynamic>>[];
      for (var resaleItem in resaleItems) {
        String finalItemName = resaleItem.selectedItem!;
        if (resaleItem.isOtherItem) {
          finalItemName = resaleItem.otherItemController.text;
          await http.post(Uri.parse('$apiBaseUrl/insert_item'), body: json.encode({'name': finalItemName}), headers: {'Content-Type': 'application/json'});
        }

        final double qty = _evaluateExpression(resaleItem.qtyController.text);
        final double? pcs = resaleItem.pcsController.text.isNotEmpty ? _evaluateExpression(resaleItem.pcsController.text) : null;

        Map<String, dynamic> dataToSave = {
          'item': finalItemName,
          'quantity': qty,
          'unit': resaleItem.selectedUnit,
          'pcs': pcs,
          'item_tag': resaleItem.tagController.text,
          'date': formattedDate,
          'time': formattedTime,
          // optional: can be left empty and filled later (edit) or in B Grade Analysis
          'rate': double.tryParse(resaleItem.rateController.text.trim()),
        };
        batch.add(dataToSave);
      }
      // entries only in pieces (no kg): average weight per piece is mandatory
      if (!mounted) return;
      if (!await ensurePieceWeights(context, batch, _selectedDate!)) {
        if (mounted) setState(() => _isLoading = false);
        return;
      }
      for (final dataToSave in batch) {
        final r = await http.post(Uri.parse('$apiBaseUrl/insert_mandi_resale'), body: json.encode(dataToSave), headers: {'Content-Type': 'application/json'});
        if (r.statusCode != 200) throw Exception(serverMessage(r, 'Could not save ${dataToSave['item']}'));
      }

      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(const SnackBar(content: Text('Mandi Resale Saved Successfully!'), backgroundColor: Colors.green));

        final oldItems = List<MandiResaleItem>.from(resaleItems);
        setState(() {
          resaleItems = [];
          _addNewItem();
        });

        WidgetsBinding.instance.addPostFrameCallback((_) {
          for (var item in oldItems) {
            item.dispose();
          }
        });

        _loadInitialData();
      }
    } catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text('Error: $e'), backgroundColor: Colors.red));
        setState(() => _isLoading = false);
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    if (!_isLoading) _shownOnce = true; // after the first load the form stays on screen (and where it was scrolled)
    return Scaffold(
      backgroundColor: Colors.blueGrey.shade50,
      appBar: AppBar(
        title: const Text('Mandi Resale', style: TextStyle(fontWeight: FontWeight.bold, color: Colors.white, fontSize: 18)),
        backgroundColor: Colors.blueGrey.shade700,
        elevation: 4,
      ),
      body: _isLoading && !_shownOnce
          ? const Center(child: CircularProgressIndicator())
          : SingleChildScrollView(
              padding: const EdgeInsets.all(16.0),
              child: Column(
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
                            ListView.builder(
                              shrinkWrap: true,
                              physics: const NeverScrollableScrollPhysics(),
                              itemCount: resaleItems.length,
                              itemBuilder: (context, index) => _buildItemEntry(index),
                            ),

                            const SizedBox(height: 18),

                            FormField<DateTime>(
                              validator: (value) {
                                if (_selectedDate == null) {
                                  return 'Please select date';
                                }
                                return null;
                              },
                              builder: (field) {
                                return InkWell(
                                  onTap: () async {
                                    final picked = await showDatePicker(
                                      context: context,
                                      initialDate: _selectedDate ?? DateTime.now(),
                                      firstDate: DateTime(2020),
                                      lastDate: DateTime(2100),
                                    );

                                    if (picked != null && mounted) {
                                      setState(() {
                                        _selectedDate = picked;
                                      });

                                      field.didChange(picked);
                                    }
                                  },
                                  borderRadius: BorderRadius.circular(12),
                                  child: InputDecorator(
                                    decoration: InputDecoration(
                                      labelText: 'Ctrl Date',
                                      border: OutlineInputBorder(
                                        borderRadius: BorderRadius.circular(12),
                                      ),
                                      prefixIcon: const Icon(Icons.calendar_today_outlined),
                                      suffixIcon: const Icon(Icons.arrow_drop_down),
                                      errorText: field.errorText,
                                    ),
                                    child: Text(
                                      _selectedDate == null
                                          ? 'Select Date'
                                          : DateFormat('dd-MM-yyyy').format(_selectedDate!),
                                      style: TextStyle(
                                        fontSize: 14,
                                        color: _selectedDate == null
                                            ? Colors.grey.shade600
                                            : Colors.black,
                                      ),
                                    ),
                                  ),
                                );
                              },
                            ),

                            const SizedBox(height: 12),

                            TextButton.icon(
                              icon: Icon(
                                Icons.add_circle_outline,
                                color: Colors.blueGrey.shade700,
                                size: 20,
                              ),
                              label: Text(
                                "Add More Items",
                                style: TextStyle(
                                  color: Colors.blueGrey.shade700,
                                  fontSize: 13,
                                ),
                              ),
                              onPressed: () => _addNewItem(scroll: true),
                            ),
                            // const SizedBox(height: 12),
                            // TextButton.icon(
                            //   icon: Icon(Icons.add_circle_outline, color: Colors.blueGrey.shade700, size: 20),
                            //   label: Text("Add More Items", style: TextStyle(color: Colors.blueGrey.shade700, fontSize: 13)),
                            //   onPressed: _addNewItem,
                            // ),
                            const SizedBox(height: 30),
                            ElevatedButton(
                              onPressed: _isLoading ? null : _submitForm,
                              style: ElevatedButton.styleFrom(
                                padding: const EdgeInsets.symmetric(vertical: 16),
                                backgroundColor: Colors.blueGrey.shade800,
                                foregroundColor: Colors.white,
                                shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(12)),
                                textStyle: const TextStyle(fontSize: 15, fontWeight: FontWeight.bold),
                              ),
                              child: const Text('Submit Mandi Resale'),
                            ),
                          ],
                        ),
                      ),
                    ),
                  ),
                  const SizedBox(height: 24),
                  const Text("Recent Mandi Resales", style: TextStyle(fontSize: 18, fontWeight: FontWeight.bold, color: Colors.blueGrey)),
                  const SizedBox(height: 8),
                  _buildMandiResalesTable(),
                ],
              ),
            ),
    );
  }

  Widget _buildItemEntry(int index) {
    if (index >= resaleItems.length) return const SizedBox.shrink();
    final resaleItem = resaleItems[index];

    return Padding(
      key: resaleItem.cardKey,
      padding: const EdgeInsets.symmetric(vertical: 8.0),
      child: Column(
        children: [
          Row(
            children: [
              Expanded(
                child: DropdownButtonFormField<String>(
                  decoration: InputDecoration(labelText: "Select Item", labelStyle: const TextStyle(fontSize: 13), border: OutlineInputBorder(borderRadius: BorderRadius.circular(12))),
                  style: const TextStyle(fontSize: 13, color: Colors.black),
                  initialValue: resaleItem.selectedItem,
                  items: _items.map((i) => DropdownMenuItem(value: i, child: Text(i, style: const TextStyle(fontSize: 13)))).toList(),
                  onChanged: (val) async {
                    if (val != null && mounted) {
                      setState(() {
                        resaleItem.selectedItem = val;
                        resaleItem.isOtherItem = (val == 'Other');
                      });
                      if (val != 'Other') {
                        setState(() {
                          resaleItem.loadingTags = true;
                          resaleItem.tagController.clear();
                          resaleItem.availableTags = [];
                        });
                        final t = await loadItemTags(val, date: _selectedDate);
                        if (mounted && resaleItems.contains(resaleItem) && resaleItem.selectedItem == val) {
                          setState(() {
                            resaleItem.loadingTags = false;
                            resaleItem.availableTags = t.tags;
                            resaleItem.tagsNotInStock = t.notInStock;
                            if (t.tags.length == 1) resaleItem.tagController.text = t.tags.first;
                          });
                        }
                      }
                    }
                  },
                ),
              ),
              if (resaleItems.length > 1) IconButton(icon: const Icon(Icons.remove_circle_outline, color: Colors.red, size: 20), onPressed: () => _removeItem(index)),
            ],
          ),
          // if (resaleItem.isOtherItem)
          //   Padding(
          //     padding: const EdgeInsets.only(top: 16.0),
          //     child: TextFormField(
          //       controller: resaleItem.otherItemController,
          //       style: const TextStyle(fontSize: 13),
          //       decoration: InputDecoration(labelText: 'Enter New Item Name', labelStyle: const TextStyle(fontSize: 13), border: OutlineInputBorder(borderRadius: BorderRadius.circular(12))),
          //     ),
          //   ),
          const SizedBox(height: 18),
          TagPickerField(
            keySeed: '${identityHashCode(resaleItem)}',
            tags: resaleItem.availableTags,
            value: resaleItem.tagController.text.isEmpty ? null : resaleItem.tagController.text,
            itemChosen: resaleItem.selectedItem != null && !resaleItem.isOtherItem,
            loading: resaleItem.loadingTags,
            notInStock: resaleItem.tagsNotInStock,
            color: Colors.blueGrey,
            onChanged: (v) => setState(() => resaleItem.tagController.text = v ?? ''),
          ),
          const SizedBox(height: 18),
          Row(
            children: [
              Expanded(
                child: TextFormField(
                  controller: resaleItem.qtyController,
                  style: const TextStyle(fontSize: 13),
                  decoration: InputDecoration(labelText: 'Quantity', labelStyle: const TextStyle(fontSize: 13), border: OutlineInputBorder(borderRadius: BorderRadius.circular(12))),
                  validator: (val) => (val == null || val.isEmpty) ? "Required" : null,
                ),
              ),
              const SizedBox(width: 10),

              



              const SizedBox(width: 10),
              DropdownButton<String>(
                value: resaleItem.selectedUnit,
                items: units.map((u) => DropdownMenuItem(value: u, child: Text(u, style: const TextStyle(fontSize: 12)))).toList(),
                onChanged: (val) => setState(() => resaleItem.selectedUnit = val!),
              ),
            ],
          ),

          
          const SizedBox(height: 18),
          TextFormField(
            controller: resaleItem.pcsController,
            style: const TextStyle(fontSize: 13),
            decoration: InputDecoration(labelText: 'Pcs (Optional)', labelStyle: const TextStyle(fontSize: 13), prefixIcon: const Icon(Icons.numbers, size: 20), border: OutlineInputBorder(borderRadius: BorderRadius.circular(12))),
          ),
          const SizedBox(height: 18),
          TextFormField(
            controller: resaleItem.rateController,
            keyboardType: const TextInputType.numberWithOptions(decimal: true),
            style: const TextStyle(fontSize: 13),
            decoration: InputDecoration(
              labelText: 'Rate ₹ per kg (Optional)',
              helperText: 'Can be filled later by editing the entry, or in B Grade Analysis',
              labelStyle: const TextStyle(fontSize: 13),
              prefixIcon: const Icon(Icons.currency_rupee, size: 20),
              border: OutlineInputBorder(borderRadius: BorderRadius.circular(12)),
            ),
          ),
          const SizedBox(height: 18),


          
        ],
      ),
    );
  }

  Widget _buildMandiResalesTable() {
    return Card(
      elevation: 4.0,
      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(12.0)),
      child: FutureBuilder<List<Map<String, dynamic>>>(
        future: _latestMandiResales,
        builder: (context, snapshot) {
          if (snapshot.connectionState == ConnectionState.waiting) return const Center(child: CircularProgressIndicator());
          if (snapshot.hasError || !snapshot.hasData || snapshot.data!.isEmpty) return const Padding(padding: EdgeInsets.all(16.0), child: Text('No data available.', style: TextStyle(fontSize: 12)));
          
          const headerStyle = TextStyle(fontWeight: FontWeight.bold, fontSize: 10);
          const cellStyle = TextStyle(fontSize: 9);

          return SingleChildScrollView(
            scrollDirection: Axis.horizontal,
            child: DataTable(
              dataRowMinHeight: 30,
              dataRowMaxHeight: double.infinity,
              columns: const [
                DataColumn(label: Text('Item', style: headerStyle)),
                DataColumn(label: Text('Tag', style: headerStyle)),
                DataColumn(label: Text('Qty', style: headerStyle)),
                DataColumn(label: Text('Rate', style: headerStyle)),
                DataColumn(label: Text('Date', style: headerStyle)),
              ],
              rows: snapshot.data!.map((sale) => DataRow(cells: [
                DataCell(Text(sale['item'] ?? '', style: cellStyle)),
                DataCell(Text(sale['item_tag'] ?? '', style: cellStyle)),
                DataCell(Text("${sale['quantity']} ${sale['unit']}", style: cellStyle)),
                DataCell(Text(sale['rate'] == null ? '-' : '₹${sale['rate']}', style: cellStyle)),
                DataCell(Text(sale['date'] ?? '', style: cellStyle)),
              ])).toList(),
            ),
          );
        },
      ),
    );
  }
}
