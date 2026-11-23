import 'package:flutter/material.dart';
import 'package:intl/intl.dart';
import 'package:math_expressions/math_expressions.dart';
import 'package:http/http.dart' as http;
import 'dart:convert';

import 'api_config.dart';
import 'po_line_selector.dart';

// Get last rate for an item from purchases
Future<double?> getLastPurchaseRateForItem(String itemName) async {
  final queryParams = {'item_name': itemName, 'table': 'purchases'};
  final uri = Uri.parse('$baseUrl/get_last_rate_for_item').replace(queryParameters: queryParams);
  final response = await http.get(uri);
  if (response.statusCode == 200) {
    final data = json.decode(response.body);
    return data['rate'] != null ? (data['rate'] as num).toDouble() : null;
  }
  return null;
}

class PurchaseItem {
  final GlobalKey cardKey = GlobalKey();
  String? selectedPoNumber;
  String? selectedItem;
  String? selectedVendor;
  String selectedUnitReceive = 'Kg';
  String selectedUnitAccept = 'Kg';
  String selectedUnitReject = 'Kg';
  String selectedUnitDump = 'Kg';

  final TextEditingController qtyReceiveController = TextEditingController();
  final TextEditingController qtyAcceptController = TextEditingController();
  final TextEditingController qtyRejectController = TextEditingController();
  final TextEditingController poNumberController = TextEditingController(); // For 'Other' PO
  final TextEditingController pcsReceiveController = TextEditingController();
  final TextEditingController pcsAcceptController = TextEditingController();
  final TextEditingController pcsRejectController = TextEditingController();
  final TextEditingController rejectionReasonController = TextEditingController();
  final TextEditingController itemTagController = TextEditingController();
  final TextEditingController rateController = TextEditingController(); // Rate for this item

  // Low Grade fields
  final TextEditingController lowGradeQtyController = TextEditingController();
  final TextEditingController lowGradeRateController = TextEditingController();
  final TextEditingController totalLowGradeAmountController = TextEditingController();

  // Underweight / overweight (paid at their own rates) and extra expense
  final TextEditingController underweightQtyController = TextEditingController();
  final TextEditingController underweightRateController = TextEditingController();
  final TextEditingController overweightQtyController = TextEditingController();
  final TextEditingController overweightRateController = TextEditingController();
  final TextEditingController extraExpenseController = TextEditingController();
  final TextEditingController extraExpenseReasonController = TextEditingController();

  // Dump at arrival: always at 0 rate (not paid)
  final TextEditingController dumpQtyController = TextEditingController();
  final TextEditingController dumpPcsController = TextEditingController();

  bool isOtherPo = false;
  bool isOtherItem = false;
  final TextEditingController otherItemController = TextEditingController();
  bool isOtherVendor = false;
  final TextEditingController otherVendorController = TextEditingController();

  double itemTotal = 0.0; // Total for this item (rate × qty_accept)

  // PO line selected for this item (rate, unit, vendor, PO number come from here)
  Map<String, dynamic>? poLine;

  void dispose() {
    qtyReceiveController.dispose();
    qtyAcceptController.dispose();
    qtyRejectController.dispose();
    poNumberController.dispose();
    pcsReceiveController.dispose();
    pcsAcceptController.dispose();
    pcsRejectController.dispose();
    rejectionReasonController.dispose();
    otherItemController.dispose();
    otherVendorController.dispose();
    itemTagController.dispose();
    rateController.dispose();

    lowGradeQtyController.dispose();
    lowGradeRateController.dispose();
    totalLowGradeAmountController.dispose();
    underweightQtyController.dispose();
    underweightRateController.dispose();
    overweightQtyController.dispose();
    overweightRateController.dispose();
    extraExpenseController.dispose();
    extraExpenseReasonController.dispose();
    dumpQtyController.dispose();
    dumpPcsController.dispose();
  }
}


class Page1 extends StatefulWidget {
  const Page1({super.key});

  @override
  State<Page1> createState() => _Page1State();
}

class _Page1State extends State<Page1> {
  final _formKey = GlobalKey<FormState>();

  DateTime? ctrlDate;
  List<PurchaseItem> purchaseItems = [];
  Map<String, dynamic>? _paymentDetails;

  // Payment controllers
  final TextEditingController _amountPaidController = TextEditingController();
  final TextEditingController _amountDueController = TextEditingController();
  String? _selectedPaymentStatus = 'Unpaid';
  String? _selectedModeOfPayment;

  // PO lines for the selected CTRL date (from /get_pos_for_entry)
  List<Map<String, dynamic>> _poLines = [];
  bool _showOtherDates = false;
  bool _loadingPOs = false;
  int _poGeneration = 0; // changes when the PO list is reloaded, resets the pickers
  final List<String> _units = ["Kg", "g", "pcs", "L", "ml"];
  Future<List<Map<String, dynamic>>>? _latestPurchases;
  bool _isLoading = true;
  bool _shownOnce = false;

  @override
  void initState() {
    super.initState();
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
      final purchasesResponse = await http.get(Uri.parse('$baseUrl/get_latest_purchases'));
      List<Map<String, dynamic>> latestPurchases = [];
      if (purchasesResponse.statusCode == 200) {
        latestPurchases = List<Map<String, dynamic>>.from(json.decode(purchasesResponse.body));
      }
      if (mounted) {
        setState(() {
          _latestPurchases = Future.value(latestPurchases);
          _isLoading = false;
        });
      }
      if (ctrlDate != null) await _loadPoLines();
    } catch (e) {
      if (mounted) {
        setState(() => _isLoading = false);
        ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text("Error: $e")));
      }
    }
  }

  /// PO lines expected on the CTRL date (plus other dates when switched on).
  Future<void> _loadPoLines() async {
    if (ctrlDate == null) return;
    setState(() => _loadingPOs = true);
    try {
      final uri = Uri.parse('$baseUrl/get_pos_for_entry').replace(queryParameters: {
        'ctrl_date': DateFormat('yyyy-MM-dd').format(ctrlDate!),
        'kind': 'produce',
        'include_other_dates': _showOtherDates ? '1' : '0',
      });
      final res = await http.get(uri);
      if (res.statusCode != 200) throw Exception(res.body);
      final lines = List<Map<String, dynamic>>.from(json.decode(res.body)['data'] as List);
      if (!mounted) return;
      setState(() {
        _poLines = lines;
        _poGeneration++;
        for (final item in purchaseItems) {
          _onLineSelected(item, null, rebuild: false);
        }
        _loadingPOs = false;
      });
    } catch (e) {
      if (!mounted) return;
      setState(() => _loadingPOs = false);
      ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text("Could not load POs: $e")));
    }
  }

  void _onLineSelected(PurchaseItem item, Map<String, dynamic>? line, {bool rebuild = true}) {
    void apply() {
      item.poLine = line;
      item.selectedVendor = line?['vendor_name']?.toString();
      item.selectedPoNumber = line?['po_number']?.toString();
      item.selectedItem = line?['item_name']?.toString();
      item.rateController.text = line == null ? '' : '${line['rate']}';
      final units = _unitsForPoUnit(line?['unit']?.toString());
      item.selectedUnitReceive = units.first;
      item.selectedUnitAccept = units.first;
      item.selectedUnitReject = units.first;
      item.selectedUnitDump = units.first;
    }
    if (rebuild) {
      setState(() {
        apply();
        item.itemTagController.clear(); // a new PO line: a new tag for it
      });
      _calculateAmountDue();
      if (line != null) _generateTag(item, silent: true);
    } else {
      apply();
    }
  }

  /// PO priced per box / bag / piece / crate: quantity is still entered in kg,
  /// and the number of boxes (the "pcs" fields) is mandatory - amount = boxes x rate.
  /// Returns that unit ('box', 'bag', 'pcs'...) or null for a PO by weight.
  String? _countUnitForPo(String? poUnit) {
    final u = unitsForPoUnit(poUnit);
    return u.length == 1 ? u.first : null;
  }

  String? _countUnit(PurchaseItem item) => _countUnitForPo(item.poLine?['unit']?.toString());

  List<String> _unitsForPoUnit(String? poUnit) =>
      _countUnitForPo(poUnit) != null ? const ['Kg', 'g'] : unitsForPoUnit(poUnit);

  List<String> _unitsFor(PurchaseItem item) => _unitsForPoUnit(item.poLine?['unit']?.toString());

  String _countLabel(String unit) {
    if (unit == 'pcs') return 'Pieces';
    final u = unit[0].toUpperCase() + unit.substring(1);
    return u.endsWith('x') || u.endsWith('s') ? '${u}es' : '${u}s';
  }

  double? _optNum(TextEditingController c) => c.text.trim().isEmpty ? null : _evaluateExpression(c.text);

  /// accepted (in PO unit) x PO rate + low grade qty x low grade rate.
  /// When accepted qty is empty, received qty is used (worst case).
  double _itemAmount(PurchaseItem item, {bool worstCaseIfEmpty = false}) {
    final rate = double.tryParse(item.rateController.text) ?? 0.0;
    final poUnit = item.poLine?['unit']?.toString();
    final hasAccepted = item.qtyAcceptController.text.trim().isNotEmpty;
    double qty = 0.0;
    if (_countUnit(item) != null) {
      // PO per box / bag / piece: number of boxes x rate per box
      final boxesAcc = _optNum(item.pcsAcceptController);
      final boxesRec = _optNum(item.pcsReceiveController) ?? 0.0;
      if (boxesAcc != null) {
        qty = boxesAcc;
      } else if (hasAccepted) {
        final kgRec = _optNum(item.qtyReceiveController) ?? 0.0;
        final kgAcc = _optNum(item.qtyAcceptController) ?? 0.0;
        qty = kgRec > 0 ? boxesRec * (kgAcc / kgRec).clamp(0.0, 1.0) : 0.0;
      } else if (worstCaseIfEmpty) {
        qty = boxesRec;
      }
    } else if (hasAccepted) {
      qty = qtyInPoUnit(_evaluateExpression(item.qtyAcceptController.text), item.selectedUnitAccept, poUnit) ?? 0.0;
    } else if (worstCaseIfEmpty) {
      qty = qtyInPoUnit(_evaluateExpression(item.qtyReceiveController.text), item.selectedUnitReceive, poUnit) ?? 0.0;
    }
    double n(TextEditingController c) => c.text.trim().isEmpty ? 0.0 : _evaluateExpression(c.text);
    final low = n(item.lowGradeQtyController);
    final lowRate = double.tryParse(item.lowGradeRateController.text) ?? 0.0;
    // empty fields count as 0
    final under = n(item.underweightQtyController) * (double.tryParse(item.underweightRateController.text) ?? 0.0);
    final over = n(item.overweightQtyController) * (double.tryParse(item.overweightRateController.text) ?? 0.0);
    final extra = n(item.extraExpenseController);
    return qty * rate + low * lowRate + under + over + extra;
  }

  @override
  void dispose() {
    for (var item in purchaseItems) {
      item.dispose();
    }
    super.dispose();
  }

  void _addNewItem({bool scroll = false}) {
    final it = PurchaseItem();
    setState(() {
      purchaseItems.add(it);
    });
    if (scroll) {
      WidgetsBinding.instance.addPostFrameCallback((_) {
        final ctx = it.cardKey.currentContext;
        if (ctx != null) {
          Scrollable.ensureVisible(ctx, duration: const Duration(milliseconds: 300), curve: Curves.easeOut, alignment: 0.05);
        }
      });
    }
  }

  void _removeItem(int index) {
    if (purchaseItems.length > 1) {
      purchaseItems[index].dispose();
      setState(() {
        purchaseItems.removeAt(index);
      });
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

  void _calculateAmountDue() {
    double totalValue = 0.0;
    for (var purchaseItem in purchaseItems) {
      purchaseItem.itemTotal = _itemAmount(purchaseItem);
      totalValue += purchaseItem.itemTotal;
    }
    double paid = _amountPaidController.text.isNotEmpty ? double.tryParse(_amountPaidController.text) ?? 0.0 : 0.0;
    double due = totalValue - paid;
    if (due < 0) due = 0;
    setState(() {
      _amountDueController.text = due.toStringAsFixed(2);
    });
  }

  void _calculateItemTotal(PurchaseItem purchaseItem) {
    setState(() {
      purchaseItem.itemTotal = _itemAmount(purchaseItem);
    });
  }

  void _calculateTotalLowGradeAmount(PurchaseItem purchaseItem) {
    final lowQty = purchaseItem.lowGradeQtyController.text.isNotEmpty
        ? _evaluateExpression(purchaseItem.lowGradeQtyController.text)
        : 0.0;
    final lowRate = purchaseItem.lowGradeRateController.text.isNotEmpty
        ? (double.tryParse(purchaseItem.lowGradeRateController.text) ?? 0.0)
        : 0.0;
    final total = lowQty * lowRate;
    setState(() {
      purchaseItem.totalLowGradeAmountController.text = total.toStringAsFixed(2);
    });
    _calculateAmountDue();
  }


  
  /// Tag of a purchase entry: VENDOR-ITEM-ddMMyy-serial. Made automatically when the PO line is chosen
  /// (and before saving, if still empty); the Generate button makes a new one.
  Future<void> _generateTag(PurchaseItem item, {bool silent = false}) async {
    // 1. Vendor check
    if (item.selectedVendor == null) {
      if (!silent) ScaffoldMessenger.of(context).showSnackBar(const SnackBar(content: Text("Please select Vendor first")));
      return;
    }

    // 2. Item check
    if (item.selectedItem == null) {
      if (!silent) ScaffoldMessenger.of(context).showSnackBar(const SnackBar(content: Text("Please select Item first")));
      return;
    }

    // 3. Date logic: PO expected date, otherwise CTRL date, otherwise today
    DateTime? dateToUse = DateTime.tryParse(item.poLine?['expected_date']?.toString() ?? '') ?? ctrlDate;
    if (dateToUse == null && silent) dateToUse = DateTime.now();

    if (dateToUse == null) {
      ScaffoldMessenger.of(context).showSnackBar(const SnackBar(content: Text("Please select CTRL date and PO first")));
      return;
    }

    // --- Tag Generation Logic ---

    // Vendor Name से पहले 3 अक्षर लेना
    String vName = item.selectedVendor!;
    if (vName.length < 3) vName = vName.padRight(3, 'X');
    String vendorPrefix = vName.substring(0, 3).toUpperCase();

    // Item Name से पहले 3 अक्षर लेना
    String iName = item.selectedItem!;
    if (iName.length < 3) iName = iName.padRight(3, 'X');
    String itemPrefix = iName.substring(0, 3).toUpperCase();

    // Date part: ddMMyy
    String dayPart = DateFormat('ddMMyy').format(dateToUse);
    
    try {
      // API call: combined prefix (Vendor + Item) ताकि sequence unique रहे
      String combinedPrefix = "$vendorPrefix$itemPrefix";
      
      final response = await http.get(Uri.parse('$baseUrl/get_next_item_tag_sequence?vendor_prefix=$combinedPrefix&day_part=$dayPart'));
      
      if (response.statusCode == 200) {
        final data = json.decode(response.body);
        int sequence = data['sequence'];
        // another line of this entry may already hold that number (not saved yet)
        bool taken(int n) => purchaseItems.any((p) =>
            !identical(p, item) && p.itemTagController.text == "$vendorPrefix-$itemPrefix-$dayPart-${n.toString().padLeft(4, '0')}");
        while (taken(sequence)) {
          sequence++;
        }
        String paddedSequence = sequence.toString().padLeft(4, '0');
        if (!mounted) return;
        
        setState(() {
          // Final Tag Format: VENDOR-ITEM-DATE-SERIAL
          // Example: SAM-MOB-020326-0001
          item.itemTagController.text = "$vendorPrefix-$itemPrefix-$dayPart-$paddedSequence";
        });
      } else {
        if (!silent && mounted) ScaffoldMessenger.of(context).showSnackBar(const SnackBar(content: Text("Failed to generate tag")));
      }
    } catch (e) {
      if (!silent && mounted) ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text("Error generating tag: $e")));
    }
  }


  // Future<void> _handleSubmit() async {
  //   final isFormValid = _formKey.currentState!.validate();
  //   final isDateSelected = ctrlDate != null;

  //   if (!isFormValid || !isDateSelected) {
  //     ScaffoldMessenger.of(context).showSnackBar(const SnackBar(
  //       content: Text("Please fill all required fields and select CTRL date."),
  //       backgroundColor: Colors.redAccent,
  //     ));
  //     return;
  //   }

  //   final String formattedTime = DateFormat('hh:mm a').format(DateTime.now());

  //   double paidAmount = _amountPaidController.text.isNotEmpty
  //       ? double.tryParse(_amountPaidController.text) ?? 0.0
  //       : 0.0;

  //   for (var purchaseItem in purchaseItems) {

  //     String finalPoNumber = purchaseItem.isOtherPo
  //         ? purchaseItem.poNumberController.text
  //         : purchaseItem.selectedPoNumber?.split(' (').first ?? '';

  //     String finalItem = purchaseItem.selectedItem!;
  //     if (purchaseItem.isOtherItem) {
  //       finalItem = purchaseItem.otherItemController.text;
  //       await http.post(
  //         Uri.parse('$baseUrl/insert_item'),
  //         headers: {'Content-Type': 'application/json'},
  //         body: json.encode({'name': finalItem}),
  //       );
  //     }

  //     String finalVendor = purchaseItem.selectedVendor!;
  //     if (purchaseItem.isOtherVendor) {
  //       finalVendor = purchaseItem.otherVendorController.text;
  //       await http.post(
  //         Uri.parse('$baseUrl/insert_purchase_vendor'),
  //         headers: {'Content-Type': 'application/json'},
  //         body: json.encode({'name': finalVendor}),
  //       );
  //     }

  //     final double? pcsReceive = purchaseItem.pcsReceiveController.text.isNotEmpty
  //         ? _evaluateExpression(purchaseItem.pcsReceiveController.text)
  //         : null;

  //     final double? pcsAccept = purchaseItem.pcsAcceptController.text.isNotEmpty
  //         ? _evaluateExpression(purchaseItem.pcsAcceptController.text)
  //         : null;

  //     final double? pcsReject = purchaseItem.pcsRejectController.text.isNotEmpty
  //         ? _evaluateExpression(purchaseItem.pcsRejectController.text)
  //         : null;

  //     /// RATE
  //     double itemRate = purchaseItem.rateController.text.isNotEmpty
  //         ? double.tryParse(purchaseItem.rateController.text) ?? 0.0
  //         : (_rateController.text.isNotEmpty
  //             ? double.tryParse(_rateController.text) ?? 0.0
  //             : 0.0);

      
  //     double itemQty = purchaseItem.qtyAcceptController.text.isNotEmpty
  //     ? _evaluateExpression(purchaseItem.qtyAcceptController.text)
  //     : _evaluateExpression(purchaseItem.qtyReceiveController.text);

  //     /// TOTAL
  //     double itemTotalValue = itemRate * itemQty;

  //     /// DUE CALCULATION
  //     double amountDue = itemTotalValue - paidAmount;

  //     if (amountDue < 0) {
  //       amountDue = 0;
  //     }

  //     Map<String, dynamic> dataToSave = {
  //       'item': finalItem,
  //       'vendor': finalVendor,
  //       'po_number': finalPoNumber,

  //       'qty_receive': _evaluateExpression(purchaseItem.qtyReceiveController.text),
  //       'unit_receive': purchaseItem.selectedUnitReceive,
  //       'pcs_receive': pcsReceive,

  //       'qty_accept': purchaseItem.qtyAcceptController.text.isNotEmpty
  //           ? _evaluateExpression(purchaseItem.qtyAcceptController.text)
  //           : null,
  //       'unit_accept': purchaseItem.selectedUnitAccept,
  //       'pcs_accept': pcsAccept,

  //       'qty_reject': purchaseItem.qtyRejectController.text.isNotEmpty
  //           ? _evaluateExpression(purchaseItem.qtyRejectController.text)
  //           : null,
  //       'unit_reject': purchaseItem.selectedUnitReject,
  //       'pcs_reject': pcsReject,

  //       'reason_for_rejection': purchaseItem.rejectionReasonController.text,

  //       'date': DateFormat('yyyy-MM-dd').format(DateTime.now()),
  //       'time': formattedTime,
  //       'ctrl_date': DateFormat('yyyy-MM-dd').format(ctrlDate!),

  //       'item_tag': purchaseItem.itemTagController.text,

  //       /// PRICE VALUES
  //       'rate': itemRate,
  //       'total_value': itemTotalValue,

  //       // Low Grade values
  //       'low_grade_qty': purchaseItem.lowGradeQtyController.text.isNotEmpty
  //           ? _evaluateExpression(purchaseItem.lowGradeQtyController.text)
  //           : 0.0,
  //       'low_grade_rate': purchaseItem.lowGradeRateController.text.isNotEmpty
  //           ? (double.tryParse(purchaseItem.lowGradeRateController.text) ?? 0.0)
  //           : 0.0,
  //       'total_low_grade_amount': purchaseItem.totalLowGradeAmountController.text.isNotEmpty
  //           ? (double.tryParse(purchaseItem.totalLowGradeAmountController.text) ?? 0.0)
  //           : 0.0,

  //       'amount_paid': paidAmount,
  //       'amount_due': amountDue,
  //       'payment_status': _selectedPaymentStatus ?? 'Unpaid',
  //       'mode_of_payment': _selectedModeOfPayment,
  //     };


  //     await http.post(
  //       Uri.parse('$baseUrl/insert_purchase'),
  //       headers: {'Content-Type': 'application/json'},
  //       body: json.encode(dataToSave),
  //     );
  //   }

  //   if (mounted) {
  //     ScaffoldMessenger.of(context).showSnackBar(const SnackBar(
  //       content: Text("Purchase(s) Saved Successfully!"),
  //       backgroundColor: Colors.green,
  //     ));
  //   }

  //   _formKey.currentState!.reset();

  //   for (var item in purchaseItems) {
  //     item.dispose();
  //   }

  //   setState(() {
  //     purchaseItems = [];
  //     ctrlDate = null;
  //   });

  //   _addNewItem();
  //   _loadInitialData();
  // }

  Future<void> _handleSubmit() async {
    // every purchase entry gets a tag: make the missing ones first
    for (final p in purchaseItems) {
      if (p.itemTagController.text.trim().isEmpty && p.poLine != null) {
        await _generateTag(p, silent: true);
      }
    }
    if (!mounted) return;
    final isFormValid = _formKey.currentState!.validate();
    final isDateSelected = ctrlDate != null;
    final allHavePo = purchaseItems.every((p) => p.poLine != null && p.poLine!['problem'] == null);

    if (!isFormValid || !isDateSelected || !allHavePo) {
      ScaffoldMessenger.of(context).showSnackBar(
        const SnackBar(
          content: Text("Please select CTRL date, vendor, PO and item, and fill all required fields."),
          backgroundColor: Colors.redAccent,
        ),
      );
      return;
    }

    final String formattedTime = DateFormat('hh:mm a').format(DateTime.now());
    final double paidAmount = _amountPaidController.text.isNotEmpty
        ? double.tryParse(_amountPaidController.text) ?? 0.0
        : 0.0;

    final List<PurchaseItem> saved = [];
    String? error;

    for (var purchaseItem in purchaseItems) {
      final line = purchaseItem.poLine!;
      double? opt(TextEditingController c) => c.text.isNotEmpty ? _evaluateExpression(c.text) : null;

      final Map<String, dynamic> dataToSave = {
        'item': line['item_name'],
        'vendor': line['vendor_name'],
        'po_number': line['po_number'],

        'qty_receive': _evaluateExpression(purchaseItem.qtyReceiveController.text),
        'unit_receive': purchaseItem.selectedUnitReceive,
        'pcs_receive': opt(purchaseItem.pcsReceiveController),

        'qty_accept': opt(purchaseItem.qtyAcceptController),
        'unit_accept': purchaseItem.selectedUnitAccept,
        'pcs_accept': opt(purchaseItem.pcsAcceptController),

        'qty_reject': opt(purchaseItem.qtyRejectController),
        'unit_reject': purchaseItem.selectedUnitReject,
        'pcs_reject': opt(purchaseItem.pcsRejectController),

        'reason_for_rejection': purchaseItem.rejectionReasonController.text,

        'date': DateFormat('yyyy-MM-dd').format(DateTime.now()),
        'time': formattedTime,
        'ctrl_date': DateFormat('yyyy-MM-dd').format(ctrlDate!),

        'item_tag': purchaseItem.itemTagController.text,

        // Rate always comes from the PO (the server also enforces this)
        'rate': line['rate'],

        'low_grade_qty': opt(purchaseItem.lowGradeQtyController) ?? 0.0,
        'low_grade_rate': purchaseItem.lowGradeRateController.text.isNotEmpty
            ? double.tryParse(purchaseItem.lowGradeRateController.text) ?? 0.0
            : 0.0,

        'underweight_qty': opt(purchaseItem.underweightQtyController) ?? 0.0,
        'underweight_rate': double.tryParse(purchaseItem.underweightRateController.text) ?? 0.0,
        'overweight_qty': opt(purchaseItem.overweightQtyController) ?? 0.0,
        'overweight_rate': double.tryParse(purchaseItem.overweightRateController.text) ?? 0.0,
        'extra_expense': opt(purchaseItem.extraExpenseController) ?? 0.0,
        'extra_expense_reason': purchaseItem.extraExpenseReasonController.text.trim(),

        // dump at arrival: rate is always 0
        'dump_qty': opt(purchaseItem.dumpQtyController) ?? 0.0,
        'dump_unit': purchaseItem.selectedUnitDump,
        'dump_pcs': opt(purchaseItem.dumpPcsController),

        'amount_paid': paidAmount,
        'payment_status': _selectedPaymentStatus ?? 'Unpaid',
        'mode_of_payment': _selectedModeOfPayment,
      };

      try {
        final res = await http.post(
          Uri.parse('$baseUrl/insert_purchase'),
          headers: {'Content-Type': 'application/json'},
          body: json.encode(dataToSave),
        );
        if (res.statusCode == 200 || res.statusCode == 201) {
          saved.add(purchaseItem);
        } else {
          String msg = res.body;
          try {
            final b = json.decode(res.body);
            msg = (b['error'] ?? b['message'] ?? res.body).toString();
          } catch (_) {}
          error = "${line['item_name']}: $msg";
          break;
        }
      } catch (e) {
        error = "${line['item_name']}: $e";
        break;
      }
    }

    if (!mounted) return;

    if (error != null) {
      // keep the entries that were not saved so they can be corrected
      setState(() {
        for (final p in saved) {
          p.dispose();
        }
        purchaseItems.removeWhere((p) => saved.contains(p));
      });
      ScaffoldMessenger.of(context).showSnackBar(SnackBar(
        content: Text("${saved.isNotEmpty ? '${saved.length} saved. ' : ''}Not saved - $error"),
        backgroundColor: Colors.red,
        duration: const Duration(seconds: 8),
      ));
      _loadInitialData();
      return;
    }

    ScaffoldMessenger.of(context).showSnackBar(
      const SnackBar(
        content: Text("Purchase(s) Saved Successfully!"),
        backgroundColor: Colors.green,
      ),
    );

    _formKey.currentState!.reset();
    for (var item in purchaseItems) {
      item.dispose();
    }
    setState(() {
      purchaseItems = [];
      _amountPaidController.clear();
      _amountDueController.clear();
    });
    _addNewItem();
    _loadInitialData();
  }

  @override
  Widget build(BuildContext context) {
    if (!_isLoading) _shownOnce = true; // after the first load the form stays on screen (and where it was scrolled)
    final scheme = Theme.of(context).colorScheme;
    return Scaffold(
      backgroundColor: Theme.of(context).scaffoldBackgroundColor,
      appBar: AppBar(
        title: const Text("Purchase Entry"),
        flexibleSpace: Container(
          decoration: const BoxDecoration(
            gradient: LinearGradient(colors: [Colors.indigo, Colors.blue], begin: Alignment.topLeft, end: Alignment.bottomRight),
          ),
        ),
        elevation: 4,
      ),
      body: _isLoading && !_shownOnce
          ? const Center(child: CircularProgressIndicator())
          : SingleChildScrollView(
              padding: const EdgeInsets.all(16.0),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  Card(
                    elevation: 4,
                    child: Padding(
                      padding: const EdgeInsets.all(20.0),
                      child: Form(
                        key: _formKey,
                        child: Column(
                          crossAxisAlignment: CrossAxisAlignment.stretch,
                          children: [
                            _buildCtrlDateButton(),
                            const SizedBox(height: 8),
                            SwitchListTile(
                              contentPadding: EdgeInsets.zero,
                              dense: true,
                              title: const Text('Show POs of other dates (late / early delivery)', style: TextStyle(fontSize: 13)),
                              value: _showOtherDates,
                              onChanged: ctrlDate == null
                                  ? null
                                  : (v) {
                                      setState(() => _showOtherDates = v);
                                      _loadPoLines();
                                    },
                            ),
                            if (_loadingPOs) const LinearProgressIndicator(),
                            ListView.builder(
                              shrinkWrap: true,
                              physics: const NeverScrollableScrollPhysics(),
                              itemCount: purchaseItems.length,
                              itemBuilder: (context, index) {
                                return _buildItemEntry(index);
                              },
                            ),
                            const SizedBox(height: 12),
                            TextButton.icon(
                              icon: const Icon(Icons.add_circle_outline, color: Colors.indigo, size: 20),
                              label: const Text("Add More Items", style: TextStyle(color: Colors.indigo, fontSize: 13)),
                              onPressed: () => _addNewItem(scroll: true),
                            ),
                            const SizedBox(height: 24),
                            // Direct Payment Section - Simple Fields
                            Card(
                              elevation: 0,
                              color: scheme.surfaceContainerHighest,
                              child: Padding(
                                padding: const EdgeInsets.all(16),
                                child: Column(
                                  crossAxisAlignment: CrossAxisAlignment.start,
                                  children: [
                                    Row(
                                      children: [
                                        Icon(Icons.payment, color: scheme.tertiary, size: 20),
                                        const SizedBox(width: 8),
                                        Text(
                                          "Payment Details",
                                          style: TextStyle(fontSize: 14, fontWeight: FontWeight.w700, color: scheme.onSurface),
                                        ),
                                      ],
                                    ),
                                    const SizedBox(height: 16),
                                    Row(
                                      children: [
                                        Expanded(
                                          child: DropdownButtonFormField<String>(
                                            initialValue: _selectedPaymentStatus,
                                            decoration: InputDecoration(
                                              labelText: 'Payment Status',
                                              prefixIcon: Icon(Icons.payment, color: scheme.tertiary, size: 18),
                                            ),
                                            items: ['Unpaid', 'Paid', 'Partial Paid'].map((e) => DropdownMenuItem(value: e, child: Text(e))).toList(),
                                            onChanged: (val) => setState(() => _selectedPaymentStatus = val),
                                          ),
                                        ),
                                      ],
                                    ),
                                    const SizedBox(height: 12),
                                    Row(
                                      children: [
                                        Expanded(
                                          child: DropdownButtonFormField<String>(
                                            initialValue: _selectedModeOfPayment,
                                            decoration: InputDecoration(
                                              labelText: 'Mode of Payment',
                                              prefixIcon: Icon(Icons.account_balance_wallet, color: scheme.tertiary, size: 18),
                                            ),
                                            items: ['Cash', 'Online', 'Imprest'].map((e) => DropdownMenuItem(value: e, child: Text(e))).toList(),
                                            onChanged: (val) => setState(() => _selectedModeOfPayment = val),
                                          ),
                                        ),
                                        const SizedBox(width: 12),
                                        Expanded(
                                          child: TextFormField(
                                            controller: _amountPaidController,
                                            keyboardType: TextInputType.number,
                                            onChanged: (value) {
                                              _calculateAmountDue(); // Auto-calculate due when paid amount changes
                                            },
                                            decoration: InputDecoration(
                                              labelText: 'Amount Paid',
                                              prefixIcon: const Icon(Icons.check_circle, color: Colors.green, size: 18),
                                            ),
                                          ),
                                        ),
                                      ],
                                    ),
                                    const SizedBox(height: 12),
                                    // Show Grand Total
                                    Container(
                                      padding: const EdgeInsets.all(12),
                                      decoration: BoxDecoration(
                                        color: Colors.green.shade100,
                                        borderRadius: BorderRadius.circular(8),
                                        border: Border.all(color: Colors.green),
                                      ),
                                      child: Row(
                                        mainAxisAlignment: MainAxisAlignment.spaceBetween,
                                        children: [
                                          const Text("Grand Total:", style: TextStyle(fontSize: 16, fontWeight: FontWeight.bold)),
                                          Builder(
                                            builder: (context) {
                                              double grandTotal = 0;
                                              bool worst = false;
                                              for (var item in purchaseItems) {
                                                if (item.qtyAcceptController.text.trim().isEmpty) worst = true;
                                                grandTotal += _itemAmount(item, worstCaseIfEmpty: true);
                                              }
                                              return Column(
                                                crossAxisAlignment: CrossAxisAlignment.end,
                                                children: [
                                                  Text("₹ ${grandTotal.toStringAsFixed(2)}", style: TextStyle(fontSize: 18, fontWeight: FontWeight.bold, color: Colors.green.shade800)),
                                                  if (worst)
                                                    Text("Worst case: accepted qty not entered, received qty used", style: TextStyle(fontSize: 11, color: Colors.orange.shade900)),
                                                ],
                                              );
                                            },
                                          ),
                                        ],
                                      ),
                                    ),
                                    const SizedBox(height: 12),
                                    TextFormField(
                                      controller: _amountDueController,
                                      keyboardType: TextInputType.number,
                                      readOnly: true, // Auto-calculated from Total - Paid
                                      decoration: InputDecoration(
                                        labelText: 'Amount Due (Auto-calculated)',
                                        prefixIcon: Icon(Icons.money_off, color: Colors.red, size: 18),
                                        filled: true,
                                        fillColor: Colors.red.shade50,
                                      ),
                                    ),
                                  ],
                                ),
                              ),
                            ),
                            
                            const SizedBox(height: 24),
                            ElevatedButton.icon(
                              icon: const Icon(Icons.cloud_upload_outlined, size: 20),
                              label: const Text("Submit Purchase"),
                              onPressed: _handleSubmit,
                              style: ElevatedButton.styleFrom(
                                backgroundColor: scheme.primary,
                                foregroundColor: scheme.onPrimary,
                              ),
                            ),
                          ],
                        ),
                      ),
                    ),
                  ),
                  const SizedBox(height: 24),
                  Text("Recent Purchases", style: TextStyle(fontSize: 18, fontWeight: FontWeight.bold, color: Colors.indigo.shade800), textAlign: TextAlign.center),
                  const SizedBox(height: 8),
                  _buildPurchasesTable(),
                ],
              ),
            ),
    );
  }

  Widget _buildItemEntry(int index) {
    final item = purchaseItems[index];
    return Container(
      key: item.cardKey,
      margin: const EdgeInsets.symmetric(vertical: 12.0),
      padding: const EdgeInsets.all(16.0),
      decoration: BoxDecoration(
        border: Border.all(color: Colors.grey.shade300),
        borderRadius: BorderRadius.circular(12.0),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            mainAxisAlignment: MainAxisAlignment.spaceBetween,
            children: [
              Text("Item #${index + 1}", style: const TextStyle(fontSize: 14, fontWeight: FontWeight.bold, color: Colors.indigo)),
              if (purchaseItems.length > 1)
                IconButton(
                  icon: Icon(Icons.remove_circle_outline, color: Colors.red.shade400, size: 20),
                  onPressed: () => _removeItem(index),
                  padding: EdgeInsets.zero,
                  constraints: const BoxConstraints(),
                ),
            ],
          ),
          const Divider(height: 20),

          PoLineSelector(
            key: ValueKey('po-$_poGeneration-${identityHashCode(item)}'),
            lines: _poLines,
            initialLine: item.poLine,
            enabled: ctrlDate != null && !_loadingPOs,
            onChanged: (line) => _onLineSelected(item, line),
          ),
          const SizedBox(height: 18),

          // Generate Item Tag Section
          Row(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Expanded(
                child: TextFormField(
                  controller: item.itemTagController,
                  style: const TextStyle(fontSize: 13),
                  decoration: InputDecoration(
                    labelText: 'Item Tag',
                    labelStyle: const TextStyle(fontSize: 13),
                    prefixIcon: Icon(Icons.tag, color: Colors.orange.shade700, size: 20),
                    border: OutlineInputBorder(borderRadius: BorderRadius.circular(12)),
                    filled: true,
                    fillColor: Colors.orange.shade50,
                  ),
                  validator: (val) => (val == null || val.isEmpty) ? "Generate tag" : null,
                ),
              ),
              const SizedBox(width: 8),
              SizedBox(
                width: 110,
                height: 56,
                child: ElevatedButton(
                  onPressed: () => _generateTag(item),
                  style: ElevatedButton.styleFrom(
                    backgroundColor: Colors.orange.shade700,
                    foregroundColor: Colors.white,
                    shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(12)),
                  ),
                  child: const Text("Generate", style: TextStyle(fontSize: 12)),
                ),
              ),
            ],
          ),

          const SizedBox(height: 24),
          _buildQuantityField(controller: item.qtyReceiveController, label: "Quantity Received", icon: Icons.move_to_inbox_outlined, units: _unitsFor(item), selectedUnit: item.selectedUnitReceive, onUnitChanged: (val) => setState(() => item.selectedUnitReceive = val!)),
          const SizedBox(height: 18),
          if (_countUnit(item) != null) ...[
            Padding(
              padding: const EdgeInsets.only(bottom: 8),
              child: Text(
                'PO is in ${_countUnit(item)}: enter the kg and the number of ${_countLabel(_countUnit(item)!).toLowerCase()}. '
                'Amount = ${_countLabel(_countUnit(item)!).toLowerCase()} accepted x rate per ${_countUnit(item)}.',
                style: TextStyle(fontSize: 11, color: Colors.indigo.shade700),
              ),
            ),
          ],
          _buildExpressionField(
            controller: item.pcsReceiveController,
            label: _countUnit(item) != null ? "${_countLabel(_countUnit(item)!)} (Received) *" : "Pcs (Received)",
            icon: Icons.numbers,
            isOptional: _countUnit(item) == null,
            onChanged: (_) {
              _calculateItemTotal(item);
              _calculateAmountDue();
            },
          ),
          const SizedBox(height: 18),
          _buildExpressionField(
            controller: item.qtyAcceptController,
            label: "Quantity Accepted (Optional)",
            icon: Icons.check_circle_outline,
            isOptional: true,
            onChanged: (value) {
              _calculateItemTotal(item);
              _calculateAmountDue();
            },
            suffixIcon: DropdownButtonHideUnderline(
              child: Padding(
                padding: const EdgeInsets.only(right: 8.0),
                child: DropdownButton<String>(
                  value: item.selectedUnitAccept,
                  items: _unitsFor(item).map((String value) => DropdownMenuItem<String>(value: value, child: Text(value, style: const TextStyle(fontSize: 12)))).toList(),
                  onChanged: (val) => setState(() => item.selectedUnitAccept = val!),
                ),
              ),
            ),
          ),
          const SizedBox(height: 18),
          _buildExpressionField(
            controller: item.pcsAcceptController,
            label: _countUnit(item) != null
                ? "${_countLabel(_countUnit(item)!)} (Accepted)${item.qtyAcceptController.text.trim().isNotEmpty ? ' *' : ''}"
                : "Pcs (Accepted)",
            icon: Icons.numbers,
            // PO per box: boxes accepted are needed when accepted kg is entered
            isOptional: _countUnit(item) == null || item.qtyAcceptController.text.trim().isEmpty,
            onChanged: (_) {
              _calculateItemTotal(item);
              _calculateAmountDue();
            },
          ),
          const SizedBox(height: 18),
          _buildQuantityField(controller: item.qtyRejectController, label: "Quantity Rejected (Optional)", icon: Icons.cancel_outlined, units: _unitsFor(item), selectedUnit: item.selectedUnitReject, onUnitChanged: (val) => setState(() => item.selectedUnitReject = val!), isOptional: true),
          const SizedBox(height: 18),
          _buildExpressionField(controller: item.pcsRejectController, label: "Pcs (Rejected)", icon: Icons.numbers, isOptional: true),
          const SizedBox(height: 18),

          // Low Grade Fields (qty, rate, total amount)
          const Text(
            'Low Grade',
            style: TextStyle(fontSize: 14, fontWeight: FontWeight.w700, color: Colors.brown),
          ),
          const SizedBox(height: 8),
          _buildExpressionField(
            controller: item.lowGradeQtyController,
            label: 'Low Grade Qty (Optional)',
            icon: Icons.inventory_2_outlined,
            isOptional: true,
            onChanged: (_) => _calculateTotalLowGradeAmount(item),
          ),
          const SizedBox(height: 18),
          _buildExpressionField(
            controller: item.lowGradeRateController,
            label: 'Low Grade Rate (Optional)',
            icon: Icons.currency_rupee,
            isOptional: true,
            onChanged: (_) => _calculateTotalLowGradeAmount(item),
          ),
          const SizedBox(height: 18),
          TextFormField(
            controller: item.totalLowGradeAmountController,
            readOnly: true,
            style: const TextStyle(fontSize: 13),
            keyboardType: TextInputType.number,
            decoration: InputDecoration(
              labelText: 'Total Low Grade Amount (Auto)',
              prefixIcon: Icon(Icons.calculate_outlined, color: Colors.brown.shade700, size: 20),
              border: OutlineInputBorder(borderRadius: BorderRadius.circular(12)),
              filled: true,
              fillColor: Colors.brown.shade50,
            ),
          ),
          const SizedBox(height: 18),

          // Dump at arrival (always at 0 rate - not paid to the vendor)
          const Text(
            'Dump (rate ₹0)',
            style: TextStyle(fontSize: 14, fontWeight: FontWeight.w700, color: Colors.brown),
          ),
          const SizedBox(height: 8),
          _buildQuantityField(
            controller: item.dumpQtyController,
            label: 'Dump Quantity (Optional)',
            icon: Icons.delete_outline,
            units: _unitsFor(item),
            selectedUnit: item.selectedUnitDump,
            onUnitChanged: (val) => setState(() => item.selectedUnitDump = val!),
            isOptional: true,
          ),
          const SizedBox(height: 12),
          _buildExpressionField(controller: item.dumpPcsController, label: 'Pcs (Dump)', icon: Icons.numbers, isOptional: true),
          const SizedBox(height: 4),
          Text('Dump is recorded at ₹0 - it does not change the amount.',
              style: TextStyle(fontSize: 11, color: Colors.grey.shade600)),
          const SizedBox(height: 18),

          // Underweight / Overweight / Extra expense (empty = 0)
          const Text(
            'Underweight / Overweight / Extra expense',
            style: TextStyle(fontSize: 14, fontWeight: FontWeight.w700, color: Colors.brown),
          ),
          const SizedBox(height: 8),
          Row(children: [
            Expanded(child: _buildExpressionField(controller: item.underweightQtyController, label: 'Underweight Qty', icon: Icons.south, isOptional: true, onChanged: (_) => _calculateAmountDue())),
            const SizedBox(width: 8),
            Expanded(child: _buildExpressionField(controller: item.underweightRateController, label: 'Underweight Rate', icon: Icons.currency_rupee, isOptional: true, onChanged: (_) => _calculateAmountDue())),
          ]),
          const SizedBox(height: 12),
          Row(children: [
            Expanded(child: _buildExpressionField(controller: item.overweightQtyController, label: 'Overweight Qty', icon: Icons.north, isOptional: true, onChanged: (_) => _calculateAmountDue())),
            const SizedBox(width: 8),
            Expanded(child: _buildExpressionField(controller: item.overweightRateController, label: 'Overweight Rate', icon: Icons.currency_rupee, isOptional: true, onChanged: (_) => _calculateAmountDue())),
          ]),
          const SizedBox(height: 12),
          _buildExpressionField(controller: item.extraExpenseController, label: 'Extra Expense (₹)', icon: Icons.add_card, isOptional: true, onChanged: (_) => _calculateAmountDue()),
          const SizedBox(height: 12),
          TextFormField(
            controller: item.extraExpenseReasonController,
            style: const TextStyle(fontSize: 13),
            decoration: InputDecoration(
              labelText: 'Reason for Extra Expense',
              labelStyle: const TextStyle(fontSize: 13),
              prefixIcon: Icon(Icons.notes, color: Colors.brown.shade300, size: 20),
              border: OutlineInputBorder(borderRadius: BorderRadius.circular(12)),
              filled: true,
              fillColor: Colors.grey.shade50,
            ),
            validator: (v) {
              final extra = item.extraExpenseController.text.trim();
              if (extra.isNotEmpty && _evaluateExpression(extra) > 0 && (v == null || v.trim().isEmpty)) {
                return 'Give the reason for the extra expense';
              }
              return null;
            },
          ),
          const SizedBox(height: 18),

          TextFormField(
            controller: item.rejectionReasonController,
            style: const TextStyle(fontSize: 13),
            decoration: InputDecoration(
              labelText: 'Reason for Rejection (Optional)',
              labelStyle: const TextStyle(fontSize: 13),
              prefixIcon: Icon(Icons.comment_outlined, color: Colors.red.shade300, size: 20),
              border: OutlineInputBorder(borderRadius: BorderRadius.circular(12)),
              filled: true,
              fillColor: Colors.grey.shade50,
            ),
          ),

        ],
      ),
    );
  }

  // Widget _buildOtherTextField({required TextEditingController controller, required String label, required String? Function(String?) validator}) {
  //   return Padding(
  //     padding: const EdgeInsets.only(top: 16.0),
  //     child: TextFormField(
  //       controller: controller,
  //       style: const TextStyle(fontSize: 13),
  //       decoration: InputDecoration(
  //           labelText: label,
  //           labelStyle: const TextStyle(fontSize: 13),
  //           prefixIcon: Icon(Icons.edit_note_outlined, color: Colors.teal.shade300, size: 20),
  //           border: OutlineInputBorder(borderRadius: BorderRadius.circular(12)),
  //           filled: true,
  //           fillColor: Colors.grey.shade50),
  //       validator: validator,
  //     ),
  //   );
  // }

  Widget _buildQuantityField({required TextEditingController controller, required String label, required IconData icon, required String selectedUnit, required Function(String?) onUnitChanged, bool isOptional = false, List<String>? units}) {
    return _buildExpressionField(
      controller: controller,
      label: label,
      icon: icon,
      isOptional: isOptional,
      suffixIcon: DropdownButtonHideUnderline(
          child: Padding(
        padding: const EdgeInsets.only(right: 8.0),
        child: DropdownButton<String>(
          value: selectedUnit,
          items: (units ?? _units).map((String value) => DropdownMenuItem<String>(value: value, child: Text(value, style: const TextStyle(fontSize: 12)))).toList(),
          onChanged: onUnitChanged,
        ),
      )),
    );
  }

  Widget _buildExpressionField({required TextEditingController controller, required String label, required IconData icon, Widget? suffixIcon, bool isOptional = false, Function(String)? onChanged}) {
    return TextFormField(
      controller: controller,
      keyboardType: TextInputType.text,
      style: const TextStyle(fontSize: 13),
      onChanged: onChanged,
      decoration: InputDecoration(
        labelText: label,
        labelStyle: const TextStyle(fontSize: 13),
        prefixIcon: Icon(icon, color: Colors.indigo.shade300, size: 20),
        border: OutlineInputBorder(borderRadius: BorderRadius.circular(12)),
        filled: true,
        fillColor: Colors.grey.shade50,
        suffixIcon: suffixIcon,
      ),
      validator: (val) {
        if (val == null || val.isEmpty) {
          return isOptional ? null : 'This field is required';
        }
        try {
          String sanitizedExpression = val.replaceAll('x', '*').replaceAll('X', '*').trim();
          if (sanitizedExpression.endsWith('+') || sanitizedExpression.endsWith('-') || sanitizedExpression.endsWith('*') || sanitizedExpression.endsWith('/')) {
            sanitizedExpression = sanitizedExpression.substring(0, sanitizedExpression.length - 1);
          }
          if (sanitizedExpression.isEmpty) {
            return isOptional ? null : 'This field is required';
          }
          Parser p = Parser();
          p.parse(sanitizedExpression);
        } catch (e) {
          return 'Invalid expression';
        }
        return null;
      },
    );
  }

  Widget _buildCtrlDateButton() {
    return OutlinedButton.icon(
      icon: const Icon(Icons.calendar_month_outlined, color: Colors.teal, size: 20),
      onPressed: () async {
        DateTime? pickedDate = await showDatePicker(context: context, initialDate: ctrlDate ?? DateTime.now(), firstDate: DateTime(2000), lastDate: DateTime(2100));
        if (pickedDate != null) {
          setState(() => ctrlDate = pickedDate);
          _loadPoLines();
        }
      },
      label: Text(ctrlDate == null ? 'Select CTRL Date (required first)' : 'CTRL: ${DateFormat('dd-MM-yy').format(ctrlDate!)}', style: TextStyle(color: ctrlDate == null ? Colors.black54 : Colors.teal.shade700, fontSize: 13)),
      style: OutlinedButton.styleFrom(padding: const EdgeInsets.symmetric(vertical: 16), side: BorderSide(color: ctrlDate == null ? Colors.grey.shade400 : Colors.teal), shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(12))),
    );
  }

  Widget _buildPurchasesTable() {
    return Card(
      elevation: 4.0,
      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(12.0)),
      clipBehavior: Clip.antiAlias,
      child: FutureBuilder<List<Map<String, dynamic>>>(
        future: _latestPurchases,
        builder: (context, snapshot) {
          if (snapshot.connectionState == ConnectionState.waiting) {
            return const Center(child: Padding(padding: EdgeInsets.all(32.0), child: CircularProgressIndicator()));
          }
          if (snapshot.hasError) {
            return Padding(padding: const EdgeInsets.all(16.0), child: Text("Error: ${snapshot.error}"));
          }
          if (!snapshot.hasData || snapshot.data!.isEmpty) {
            return const Center(child: Padding(padding: EdgeInsets.all(16.0), child: Text("No purchase records found.")));
          }
          final purchases = snapshot.data!;
          const cellStyle = TextStyle(fontSize: 8);
          return SingleChildScrollView(
            scrollDirection: Axis.horizontal,
            child: DataTable(
              dataRowMinHeight: 30,
              dataRowMaxHeight: double.infinity,
              headingRowColor: WidgetStateProperty.all(Colors.indigo.shade100),
              columns: const [
                DataColumn(label: Text('Tag', style: TextStyle(fontWeight: FontWeight.bold, fontSize: 9))),
                DataColumn(label: Text('Item', style: TextStyle(fontWeight: FontWeight.bold, fontSize: 9))),
                DataColumn(label: Text('Vendor', style: TextStyle(fontWeight: FontWeight.bold, fontSize: 9))),
                DataColumn(label: Text('PO Num', style: TextStyle(fontWeight: FontWeight.bold, fontSize: 9))),
                DataColumn(label: Text('Received', style: TextStyle(fontWeight: FontWeight.bold, fontSize: 9))),
                DataColumn(label: Text('Accepted', style: TextStyle(fontWeight: FontWeight.bold, fontSize: 9))),
                DataColumn(label: Text('Rejected', style: TextStyle(fontWeight: FontWeight.bold, fontSize: 9))),
                DataColumn(label: Text('Rate', style: TextStyle(fontWeight: FontWeight.bold, fontSize: 9))),
                DataColumn(label: Text('Amount of Accepted', style: TextStyle(fontWeight: FontWeight.bold, fontSize: 9))),
                DataColumn(label: Text('Total Amount', style: TextStyle(fontWeight: FontWeight.bold, fontSize: 9))),



                DataColumn(label: Text('Payment Status', style: TextStyle(fontWeight: FontWeight.bold, fontSize: 9))),
                DataColumn(label: Text('Paid', style: TextStyle(fontWeight: FontWeight.bold, fontSize: 9))),
                DataColumn(label: Text('Due', style: TextStyle(fontWeight: FontWeight.bold, fontSize: 9))),
                DataColumn(label: Text('Mode', style: TextStyle(fontWeight: FontWeight.bold, fontSize: 9))),
                DataColumn(label: Text('Date', style: TextStyle(fontWeight: FontWeight.bold, fontSize: 9))),
                DataColumn(label: Text('CTRL Date', style: TextStyle(fontWeight: FontWeight.bold, fontSize: 9))),
                DataColumn(label: Text('Reason', style: TextStyle(fontWeight: FontWeight.bold, fontSize: 9))),
                DataColumn(label: Text('Low Grade Qty', style: TextStyle(fontWeight: FontWeight.bold, fontSize: 9))),
                DataColumn(label: Text('Low Grade Rate', style: TextStyle(fontWeight: FontWeight.bold, fontSize: 9))),
                DataColumn(label: Text('Low Grade Amount', style: TextStyle(fontWeight: FontWeight.bold, fontSize: 9))),
              ],
              rows: purchases.map((row) {
                final rate = (row['rate'] as num?)?.toDouble() ?? 0.0;
                final qtyAccept = (row['qty_accept'] as num?)?.toDouble() ?? 0.0;
                final qtyReceive = (row['qty_receive'] as num?)?.toDouble() ?? 0.0;
                final qtyReject = (row['qty_reject'] as num?)?.toDouble() ?? 0.0;
                final unitReceive = row['unit_receive']?.toString() ?? '';
                final unitAccept = row['unit_accept']?.toString() ?? '';
                final unitReject = row['unit_reject']?.toString() ?? '';
                final totalValue = (row['amount_of_accepted'] as num?)?.toDouble() ?? (row['total_value'] as num?)?.toDouble() ?? (rate * qtyAccept);
                final totalAmount = (row['total_amount'] as num?)?.toDouble() ?? totalValue;

                final paymentStatus = row['payment_status']?.toString() ?? 'Unpaid';

                final double dbAmountPaid = (row['amount_paid'] as num?)?.toDouble() ?? 0.0;
                // final double paidAmount = paymentStatus == 'Paid' ? totalValue : (paymentStatus == 'Partial Paid' ? dbAmountPaid : 0.0);
                // final double dueAmount = paymentStatus == 'Paid' ? 0.0 : (totalValue - paidAmount);
                
                final double paidAmount = (row['amount_paid'] as num?)?.toDouble() ?? 0.0;
                final double dueAmount = (row['amount_due'] as num?)?.toDouble() ?? 0.0;

                return DataRow(cells: [
                  DataCell(Text(row['item_tag']?.toString() ?? '', style: cellStyle)),
                  DataCell(Text(row['item']?.toString() ?? '', style: cellStyle)),
                  DataCell(Text(row['vendor']?.toString() ?? '', style: cellStyle)),
                  DataCell(Text(row['po_number']?.toString() ?? '', style: cellStyle)),
                  DataCell(Text('${qtyReceive.toStringAsFixed(2)} $unitReceive', style: cellStyle)),
                  DataCell(Text('${qtyAccept.toStringAsFixed(2)} $unitAccept', style: cellStyle)),
                  DataCell(Text('${qtyReject.toStringAsFixed(2)} $unitReject', style: cellStyle)),
                  DataCell(Text(rate.toStringAsFixed(2), style: cellStyle)),
                  DataCell(Text(totalValue.toStringAsFixed(2), style: cellStyle)),
                  DataCell(Text(totalAmount.toStringAsFixed(2), style: cellStyle)),

                  DataCell(
                    Text(

                      paymentStatus,
                      style: TextStyle(
                        fontSize: 8,
                        fontWeight: FontWeight.bold,
                        color: paymentStatus == 'Paid' 
                            ? Colors.green 
                            : (paymentStatus == 'Partial Paid' ? Colors.orange : Colors.red),
                      ),
                    ),
                  ),
                  DataCell(Text(paidAmount.toStringAsFixed(2), style: const TextStyle(fontSize: 8, color: Colors.green))),
                  DataCell(Text(dueAmount.toStringAsFixed(2), style: const TextStyle(fontSize: 8, color: Colors.red))),
                  DataCell(Text(row['mode_of_payment']?.toString() ?? '-', style: cellStyle)),
                  DataCell(Text(row['date'] != null ? DateFormat('dd-MM-yy').format(DateTime.parse(row['date'])) : '', style: cellStyle)),
                  DataCell(Text(row['ctrl_date'] != null ? DateFormat('dd-MM-yy').format(DateTime.parse(row['ctrl_date'])) : '', style: cellStyle)),
                  DataCell(Text(row['reason_for_rejection']?.toString() ?? '-', style: cellStyle)),
                  DataCell(Text(((row['low_grade_qty'] as num?)?.toDouble() ?? 0.0).toStringAsFixed(2), style: cellStyle)),
                  DataCell(Text(((row['low_grade_rate'] as num?)?.toDouble() ?? 0.0).toStringAsFixed(2), style: cellStyle)),
                  DataCell(Text(((row['total_low_grade_amount'] as num?)?.toDouble() ?? 0.0).toStringAsFixed(2), style: cellStyle)),
                ]);
              }).toList(),
            ),
          );
        },
      ),
    );
  }
}
