import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:http/http.dart' as http;
import 'package:intl/intl.dart';

import '../api_config.dart';

/// Item tags (lots) of an item for a sales / B grade / mandi / dump entry.
class ItemTags {
  final List<String> tags; // tags to offer
  final Map<String, String> poOfTag; // tag -> PO number of its purchase entry
  final Map<String, String> vendorOfTag; // tag -> vendor
  final bool notInStock; // no tag in the last stock update: every tag of the item is offered
  const ItemTags(this.tags, this.poOfTag, this.vendorOfTag, this.notInStock);
  static const empty = ItemTags([], {}, {}, false);
}

/// Tags that can still be in stock on the date (server rule: last stock update + later purchases).
/// When none is left, all tags of the item are offered (so the entry is not blocked).
Future<ItemTags> loadItemTags(String item, {DateTime? date}) async {
  if (item.trim().isEmpty || item == 'Other') return ItemTags.empty;
  final q = {'item_name': item, if (date != null) 'date': DateFormat('yyyy-MM-dd').format(date)};
  List<String> inStock = [];
  final po = <String, String>{};
  final vendor = <String, String>{};
  final all = <String>[];
  try {
    final res = await Future.wait([
      http.get(Uri.parse('$baseUrl/get_purchased_tags_for_item').replace(queryParameters: q)),
      http.get(Uri.parse('$baseUrl/purchase_tags').replace(queryParameters: {'item_name': item})),
    ]);
    if (res[0].statusCode == 200) {
      inStock = List<String>.from((jsonDecode(res[0].body) as List).map((e) => '$e'));
    }
    if (res[1].statusCode == 200) {
      for (final e in (jsonDecode(res[1].body) as List)) {
        final m = Map<String, dynamic>.from(e as Map);
        final t = '${m['tag'] ?? ''}'.trim();
        if (t.isEmpty) continue;
        all.add(t);
        po[t] = '${m['po_number'] ?? ''}';
        vendor[t] = '${m['vendor'] ?? ''}';
      }
    }
  } catch (_) {}
  if (inStock.isNotEmpty) return ItemTags(inStock, po, vendor, false);
  return ItemTags(all, po, vendor, all.isNotEmpty);
}

/// Purchase entries' tags of an item (newest first), optionally of one vendor - for Vendor Rejection.
Future<List<Map<String, dynamic>>> loadPurchaseTags(String item, {String? vendor}) async {
  if (item.trim().isEmpty || item == 'Other') return [];
  try {
    final res = await http.get(Uri.parse('$baseUrl/purchase_tags')
        .replace(queryParameters: {'item_name': item, if (vendor != null && vendor.isNotEmpty && vendor != 'Other') 'vendor': vendor}));
    if (res.statusCode == 200) {
      return (jsonDecode(res.body) as List).map((e) => Map<String, dynamic>.from(e as Map)).toList();
    }
  } catch (_) {}
  return [];
}

/// Server message of a refused entry (e.g. "choose the item tag ...").
String serverMessage(http.Response res, String fallback) {
  try {
    final b = jsonDecode(res.body);
    if (b is Map) return '${b['message'] ?? b['error'] ?? fallback}';
  } catch (_) {}
  return fallback;
}

/// Required tag dropdown.
class TagPickerField extends StatelessWidget {
  final String keySeed; // unique per entry row
  final List<String> tags;
  final String? value;
  final ValueChanged<String?> onChanged;
  final bool itemChosen;
  final bool loading;
  final bool notInStock;
  final Color? color;
  final String Function(String tag)? describe;

  const TagPickerField({
    super.key,
    required this.keySeed,
    required this.tags,
    required this.value,
    required this.onChanged,
    required this.itemChosen,
    this.loading = false,
    this.notInStock = false,
    this.color,
    this.describe,
  });

  @override
  Widget build(BuildContext context) {
    final v = tags.contains(value) ? value : null;
    return DropdownButtonFormField<String>(
      key: ValueKey('tag|$keySeed|$v|${tags.join(',')}|$loading'),
      initialValue: v,
      isExpanded: true,
      decoration: InputDecoration(
        labelText: 'Item Tag *',
        labelStyle: const TextStyle(fontSize: 13),
        prefixIcon: Icon(Icons.tag, color: color ?? Colors.green.shade300, size: 20),
        suffixIcon: loading ? const Padding(padding: EdgeInsets.all(14), child: SizedBox(width: 16, height: 16, child: CircularProgressIndicator(strokeWidth: 2))) : null,
        border: OutlineInputBorder(borderRadius: BorderRadius.circular(12)),
        filled: true,
        fillColor: Colors.grey.shade50,
        helperText: !itemChosen || loading
            ? null
            : tags.isEmpty
                ? 'No tag found for this item'
                : notInStock
                    ? 'No tag left in the last stock update - showing all tags of the item'
                    : null,
        helperMaxLines: 2,
      ),
      style: const TextStyle(fontSize: 13, color: Colors.black),
      items: [
        for (final t in tags)
          DropdownMenuItem(
            value: t,
            child: Text(describe == null ? t : describe!(t), overflow: TextOverflow.ellipsis, style: const TextStyle(fontSize: 13)),
          ),
      ],
      onChanged: onChanged,
      validator: (val) {
        if (!itemChosen || loading) return null;
        if (tags.isNotEmpty && (val == null || val.isEmpty)) return 'Select the item tag';
        return null;
      },
    );
  }
}

/// Scrolls a just-added entry into view (instead of leaving the page where it was).
void scrollIntoViewLater(GlobalKey key) {
  WidgetsBinding.instance.addPostFrameCallback((_) {
    final ctx = key.currentContext;
    if (ctx != null) {
      Scrollable.ensureVisible(ctx, duration: const Duration(milliseconds: 300), curve: Curves.easeOut, alignment: 0.05);
    }
  });
}
