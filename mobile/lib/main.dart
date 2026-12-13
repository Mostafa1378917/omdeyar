import 'dart:async';
import 'dart:convert';
import 'package:flutter/material.dart';
import 'package:http/http.dart' as http;
import 'package:shared_preferences/shared_preferences.dart';
import 'package:mobile_scanner/mobile_scanner.dart';

void main() => runApp(const HesabDarApp());

class HesabDarApp extends StatelessWidget {
  const HesabDarApp({super.key});
  @override
  Widget build(BuildContext context) => MaterialApp(
    title: 'Hesab.Dar',
    debugShowCheckedModeBanner: false,
    theme: ThemeData(colorScheme: ColorScheme.fromSeed(seedColor: const Color(0xFF176B45)), useMaterial3: true),
    home: const DashboardPage(),
  );
}

class DashboardPage extends StatefulWidget {
  const DashboardPage({super.key});
  @override
  State<DashboardPage> createState() => _DashboardPageState();
}

class _DashboardPageState extends State<DashboardPage> with WidgetsBindingObserver {
  final Map<String, dynamic> cache = {};
  String baseUrl = '';
  String token = '';
  String error = '';
  bool loading = false;
  DateTime? lastSync;
  Timer? timer;
  int tab = 0;

  static const endpoints = ['/api/v1/dashboard', '/api/v1/products', '/api/v1/customers', '/api/v1/sales', '/api/v1/purchases', '/api/v1/accounts', '/api/v1/transactions'];

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    _loadSettings();
  }

  @override
  void dispose() {
    timer?.cancel();
    WidgetsBinding.instance.removeObserver(this);
    super.dispose();
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state == AppLifecycleState.resumed) refreshAll();
  }

  Future<void> _loadSettings() async {
    final prefs = await SharedPreferences.getInstance();
    baseUrl = prefs.getString('server') ?? '';
    token = prefs.getString('token') ?? '';
    for (final path in endpoints) {
      final raw = prefs.getString('cache:$path');
      if (raw != null) {
        try { cache[path] = jsonDecode(raw); } catch (_) {}
      }
    }
    final stamp = prefs.getString('last_sync');
    if (stamp != null) lastSync = DateTime.tryParse(stamp);
    if (mounted) setState(() {});
    if (baseUrl.isNotEmpty && token.isNotEmpty) {
      await refreshAll();
      timer = Timer.periodic(const Duration(hours: 1), (_) => refreshAll());
    }
  }

  Future<void> refreshAll() async {
    if (baseUrl.isEmpty || token.isEmpty || loading) return;
    setState(() { loading = true; error = ''; });
    final prefs = await SharedPreferences.getInstance();
    try {
      for (final path in endpoints) {
        final uri = Uri.parse('${baseUrl.replaceAll(RegExp(r'/+$'), '')}$path');
        final response = await http.get(uri, headers: {'Authorization': 'Bearer $token'}).timeout(const Duration(seconds: 15));
        if (response.statusCode != 200) throw Exception('پاسخ سرور برای $path: ${response.statusCode}');
        final data = jsonDecode(utf8.decode(response.bodyBytes));
        cache[path] = data;
        await prefs.setString('cache:$path', jsonEncode(data));
      }
      lastSync = DateTime.now();
      await prefs.setString('last_sync', lastSync!.toIso8601String());
    } catch (e) {
      error = 'اتصال برقرار نشد؛ اطلاعات ذخیره‌شده نمایش داده می‌شود. $e';
    } finally {
      if (mounted) setState(() { loading = false; });
    }
  }

  Future<void> openSettings() async {
    final serverController = TextEditingController(text: baseUrl);
    final tokenController = TextEditingController(text: token);
    final saved = await showDialog<bool>(context: context, builder: (context) => AlertDialog(
      title: const Text('اتصال خصوصی Tailscale'),
      content: Column(mainAxisSize: MainAxisSize.min, children: [
        TextField(controller: serverController, decoration: const InputDecoration(labelText: 'آدرس رایانه', hintText: 'http://100.x.x.x:8765'), keyboardType: TextInputType.url),
        const SizedBox(height: 12),
        TextField(controller: tokenController, decoration: const InputDecoration(labelText: 'توکن دسترسی'), obscureText: true),
        const SizedBox(height: 8),
        const Text('برای اتصال از طریق اینترنت، Tailscale باید روی گوشی و رایانه نصب، با یک حساب مشترک وارد و Connected باشد. اتصال QR در تنظیمات رایانه انجام می‌شود.', style: TextStyle(fontSize: 12)),
      ]),
      actions: [
        TextButton(onPressed: () => Navigator.pop(context, false), child: const Text('انصراف')),
        FilledButton(onPressed: () => Navigator.pop(context, true), child: const Text('ذخیره')),
      ],
    ));
    if (saved == true) {
      baseUrl = serverController.text.trim();
      token = tokenController.text.trim();
      final prefs = await SharedPreferences.getInstance();
      await prefs.setString('server', baseUrl);
      await prefs.setString('token', token);
      timer?.cancel();
      await refreshAll();
      timer = Timer.periodic(const Duration(hours: 1), (_) => refreshAll());
    }
    serverController.dispose();
    tokenController.dispose();
  }

  Future<void> scanAndPair() async {
    var handled = false;
    final raw = await showDialog<String>(
      context: context,
      builder: (dialogContext) => AlertDialog(
        title: const Text('اسکن کد اتصال رایانه'),
        content: SizedBox(
          width: 300,
          height: 300,
          child: MobileScanner(
            onDetect: (capture) {
              if (handled || capture.barcodes.isEmpty) return;
              final value = capture.barcodes.first.rawValue;
              if (value == null || value.isEmpty) return;
              try {
                final data = jsonDecode(value) as Map<String, dynamic>;
                if (data['type'] != 'hesabdar_pair' || data['version'] != 2 || data['network'] != 'tailscale') return;
                final url = data['url'] as String?;
                final accessToken = data['token'] as String?;
                final parsed = Uri.tryParse(url ?? '');
                final octets = parsed?.host.split('.') ?? <String>[];
                final secondOctet = octets.length == 4 ? int.tryParse(octets[1]) : null;
                final validTailnetIp = octets.length == 4 && octets[0] == '100' &&
                    secondOctet != null && secondOctet >= 64 && secondOctet <= 127 &&
                    octets.every((part) {
                      final number = int.tryParse(part);
                      return number != null && number >= 0 && number <= 255;
                    });
                if (parsed == null || parsed.host.isEmpty ||
                    (parsed.scheme != 'http' && parsed.scheme != 'https') ||
                    !validTailnetIp || accessToken == null || accessToken.isEmpty) return;
                handled = true;
                Navigator.of(dialogContext).pop(value);
              } catch (_) {
                // Ignore QR codes that do not belong to Hesab.Dar.
              }
            },
          ),
        ),
        actions: [
          TextButton(onPressed: () => Navigator.pop(dialogContext), child: const Text('انصراف')),
        ],
      ),
    );
    if (raw == null || !mounted) return;
    try {
      final data = jsonDecode(raw) as Map<String, dynamic>;
      final nextUrl = (data['url'] as String).replaceAll(RegExp(r'/+$'), '');
      final nextToken = data['token'] as String;
      final prefs = await SharedPreferences.getInstance();
      await prefs.setString('server', nextUrl);
      await prefs.setString('token', nextToken);
      baseUrl = nextUrl;
      token = nextToken;
      timer?.cancel();
      if (mounted) setState(() { error = ''; });
      await refreshAll();
      timer = Timer.periodic(const Duration(hours: 1), (_) => refreshAll());
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
          const SnackBar(content: Text('کد اتصال ذخیره شد؛ دریافت اطلاعات آغاز شد.')),
        );
      }
    } catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(content: Text('کد اتصال معتبر نیست: $e')),
        );
      }
    }
  }

  String rial(dynamic value) {
    final n = (value is num ? value : num.tryParse('$value') ?? 0).round();
    final s = n.abs().toString();
    final out = StringBuffer();
    for (var i = 0; i < s.length; i++) {
      if (i > 0 && (s.length - i) % 3 == 0) out.write(',');
      out.write(s[i]);
    }
    return '${n < 0 ? '-' : ''}$out ریال';
  }

  List<dynamic> listAt(String path) => cache[path] is List ? cache[path] as List : const [];

  @override
  Widget build(BuildContext context) {
    final pages = [_dashboard(), _products(), _customers(), _sales(), _purchases()];
    return Directionality(textDirection: TextDirection.rtl, child: Scaffold(
      appBar: AppBar(title: const Text('Hesab.Dar'), actions: [
        IconButton(onPressed: scanAndPair, tooltip: 'اتصال با QR Code', icon: const Icon(Icons.qr_code_scanner)),
        IconButton(onPressed: loading ? null : refreshAll, icon: loading ? const SizedBox(width: 20, height: 20, child: CircularProgressIndicator(strokeWidth: 2)) : const Icon(Icons.sync)),
        IconButton(onPressed: openSettings, icon: const Icon(Icons.settings)),
      ]),
      body: Column(children: [
        if (error.isNotEmpty) MaterialBanner(content: Text(error, style: const TextStyle(fontSize: 12)), actions: [TextButton(onPressed: refreshAll, child: const Text('تلاش مجدد'))]),
        if (lastSync != null) Padding(padding: const EdgeInsets.all(8), child: Text('آخرین دریافت: ${lastSync!.toLocal().toString().substring(0, 16)}', style: Theme.of(context).textTheme.bodySmall)),
        Expanded(child: pages[tab]),
      ]),
      bottomNavigationBar: NavigationBar(selectedIndex: tab, onDestinationSelected: (v) => setState(() => tab = v), destinations: const [
        NavigationDestination(icon: Icon(Icons.dashboard_outlined), selectedIcon: Icon(Icons.dashboard), label: 'داشبورد'),
        NavigationDestination(icon: Icon(Icons.inventory_2_outlined), label: 'کالاها'),
        NavigationDestination(icon: Icon(Icons.people_outline), label: 'مشتریان'),
        NavigationDestination(icon: Icon(Icons.receipt_long_outlined), label: 'فروش‌ها'),
        NavigationDestination(icon: Icon(Icons.shopping_cart_outlined), label: 'خریدها'),
      ]),
    ));
  }

  Widget _dashboard() {
    final d = cache['/api/v1/dashboard'] as Map<String, dynamic>?;
    if (d == null) return _empty('برای دریافت اطلاعات، Tailscale را روی هر دو دستگاه فعال کنید و QR اتصال را از تنظیمات نسخه ویندوز اسکن کنید.');
    final cards = [
      ('فروش امروز', rial(d['today_sales_total_rial']), Icons.point_of_sale),
      ('تعداد فاکتور امروز', '${d['today_sales_count'] ?? 0}', Icons.receipt),
      ('تعداد کالا', '${d['active_products'] ?? 0}', Icons.inventory),
      ('مشتریان', '${d['customers'] ?? 0}', Icons.people),
      ('مطالبات از مشتریان', rial(d['customer_receivables_rial']), Icons.account_balance_wallet),
      ('بدهی به تأمین‌کنندگان', rial(d['supplier_payables_rial']), Icons.payments),
      ('کالاهای ناموجود', '${d['out_of_stock_products'] ?? 0}', Icons.warning_amber),
    ];
    return RefreshIndicator(onRefresh: refreshAll, child: ListView(padding: const EdgeInsets.all(12), children: [
      GridView.builder(shrinkWrap: true, physics: const NeverScrollableScrollPhysics(), itemCount: cards.length, gridDelegate: const SliverGridDelegateWithFixedCrossAxisCount(crossAxisCount: 2, childAspectRatio: 1.45, crossAxisSpacing: 10, mainAxisSpacing: 10), itemBuilder: (_, i) {
        final c = cards[i];
        return Card(child: Padding(padding: const EdgeInsets.all(12), child: Column(crossAxisAlignment: CrossAxisAlignment.start, mainAxisAlignment: MainAxisAlignment.spaceBetween, children: [
          Icon(c.$3, color: Theme.of(context).colorScheme.primary),
          Text(c.$1, style: const TextStyle(fontSize: 12)),
          FittedBox(fit: BoxFit.scaleDown, alignment: Alignment.centerRight, child: Text(c.$2, style: const TextStyle(fontSize: 17, fontWeight: FontWeight.bold))),
        ])));
      }),
    ]));
  }

  Widget _products() => _genericList('/api/v1/products', (m) => [
    m['name'] ?? '', '${m['stock'] ?? 0} ${m['unit'] ?? ''}',
    'عمده: ${rial(m['wholesale_price'])}', 'خرده: ${rial(m['sell_price'])}'
  ]);
  Widget _customers() => _genericList('/api/v1/customers', (m) => [
    m['name'] ?? '', m['phone'] ?? '', 'مانده: ${rial(m['balance'])}'
  ]);
  Widget _sales() => _genericList('/api/v1/sales', (m) => [
    'فاکتور شماره ${m['id']}', m['customer_name'] ?? '',
    'مبلغ: ${rial(m['total'])}', 'باقی‌مانده: ${rial(m['remaining'])}', m['created_at'] ?? ''
  ]);

  Widget _purchases() => _genericList('/api/v1/purchases', (m) => [
    'فاکتور خرید شماره ${m['id']}', m['supplier_name'] ?? '',
    'مبلغ: ${rial(m['total'])}', 'باقی‌مانده: ${rial(m['remaining'])}', m['created_at'] ?? ''
  ]);

  Widget _genericList(String path, List<String> Function(Map<String, dynamic>) fields) {
    final items = listAt(path);
    if (items.isEmpty) return _empty('اطلاعاتی برای نمایش وجود ندارد یا هنوز دریافت نشده است.');
    return RefreshIndicator(onRefresh: refreshAll, child: ListView.separated(
      padding: const EdgeInsets.all(12), itemCount: items.length,
      separatorBuilder: (_, __) => const Divider(height: 1),
      itemBuilder: (_, i) {
        final m = Map<String, dynamic>.from(items[i] as Map);
        final lines = fields(m);
        return ListTile(title: Text(lines.first, style: const TextStyle(fontWeight: FontWeight.w600)), subtitle: Text(lines.skip(1).where((s) => s.isNotEmpty).join('\n')), isThreeLine: lines.length > 2);
      },
    ));
  }

  Widget _empty(String message) => Center(child: Padding(padding: const EdgeInsets.all(24), child: Text(message, textAlign: TextAlign.center)));
}
).hasMatch(parsed.host) ||
                    accessToken == null || accessToken.isEmpty) return;
                handled = true;
                Navigator.of(dialogContext).pop(value);
              } catch (_) {
                // Ignore QR codes that do not belong to Hesab.Dar.
              }
            },
          ),
        ),
        actions: [
          TextButton(onPressed: () => Navigator.pop(dialogContext), child: const Text('انصراف')),
        ],
      ),
    );
    if (raw == null || !mounted) return;
    try {
      final data = jsonDecode(raw) as Map<String, dynamic>;
      final nextUrl = (data['url'] as String).replaceAll(RegExp(r'/+$'), '');
      final nextToken = data['token'] as String;
      final prefs = await SharedPreferences.getInstance();
      await prefs.setString('server', nextUrl);
      await prefs.setString('token', nextToken);
      baseUrl = nextUrl;
      token = nextToken;
      timer?.cancel();
      if (mounted) setState(() { error = ''; });
      await refreshAll();
      timer = Timer.periodic(const Duration(hours: 1), (_) => refreshAll());
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
          const SnackBar(content: Text('کد اتصال ذخیره شد؛ دریافت اطلاعات آغاز شد.')),
        );
      }
    } catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(content: Text('کد اتصال معتبر نیست: $e')),
        );
      }
    }
  }

  String rial(dynamic value) {
    final n = (value is num ? value : num.tryParse('$value') ?? 0).round();
    final s = n.abs().toString();
    final out = StringBuffer();
    for (var i = 0; i < s.length; i++) {
      if (i > 0 && (s.length - i) % 3 == 0) out.write(',');
      out.write(s[i]);
    }
    return '${n < 0 ? '-' : ''}$out ریال';
  }

  List<dynamic> listAt(String path) => cache[path] is List ? cache[path] as List : const [];

  @override
  Widget build(BuildContext context) {
    final pages = [_dashboard(), _products(), _customers(), _sales()];
    return Directionality(textDirection: TextDirection.rtl, child: Scaffold(
      appBar: AppBar(title: const Text('Hesab.Dar'), actions: [
        IconButton(onPressed: scanAndPair, tooltip: 'اتصال با QR Code', icon: const Icon(Icons.qr_code_scanner)),
        IconButton(onPressed: loading ? null : refreshAll, icon: loading ? const SizedBox(width: 20, height: 20, child: CircularProgressIndicator(strokeWidth: 2)) : const Icon(Icons.sync)),
        IconButton(onPressed: openSettings, icon: const Icon(Icons.settings)),
      ]),
      body: Column(children: [
        if (error.isNotEmpty) MaterialBanner(content: Text(error, style: const TextStyle(fontSize: 12)), actions: [TextButton(onPressed: refreshAll, child: const Text('تلاش مجدد'))]),
        if (lastSync != null) Padding(padding: const EdgeInsets.all(8), child: Text('آخرین دریافت: ${lastSync!.toLocal().toString().substring(0, 16)}', style: Theme.of(context).textTheme.bodySmall)),
        Expanded(child: pages[tab]),
      ]),
      bottomNavigationBar: NavigationBar(selectedIndex: tab, onDestinationSelected: (v) => setState(() => tab = v), destinations: const [
        NavigationDestination(icon: Icon(Icons.dashboard_outlined), selectedIcon: Icon(Icons.dashboard), label: 'داشبورد'),
        NavigationDestination(icon: Icon(Icons.inventory_2_outlined), label: 'کالاها'),
        NavigationDestination(icon: Icon(Icons.people_outline), label: 'مشتریان'),
        NavigationDestination(icon: Icon(Icons.receipt_long_outlined), label: 'فروش‌ها'),
      ]),
    ));
  }

  Widget _dashboard() {
    final d = cache['/api/v1/dashboard'] as Map<String, dynamic>?;
    if (d == null) return _empty('برای دریافت اطلاعات، اتصال رایانه را در تنظیمات وارد کنید.');
    final cards = [
      ('فروش امروز', rial(d['today_sales_total_rial']), Icons.point_of_sale),
      ('تعداد فاکتور امروز', '${d['today_sales_count'] ?? 0}', Icons.receipt),
      ('تعداد کالا', '${d['active_products'] ?? 0}', Icons.inventory),
      ('مشتریان', '${d['customers'] ?? 0}', Icons.people),
      ('مطالبات از مشتریان', rial(d['customer_receivables_rial']), Icons.account_balance_wallet),
      ('بدهی به تأمین‌کنندگان', rial(d['supplier_payables_rial']), Icons.payments),
      ('کالاهای ناموجود', '${d['out_of_stock_products'] ?? 0}', Icons.warning_amber),
    ];
    return RefreshIndicator(onRefresh: refreshAll, child: ListView(padding: const EdgeInsets.all(12), children: [
      GridView.builder(shrinkWrap: true, physics: const NeverScrollableScrollPhysics(), itemCount: cards.length, gridDelegate: const SliverGridDelegateWithFixedCrossAxisCount(crossAxisCount: 2, childAspectRatio: 1.45, crossAxisSpacing: 10, mainAxisSpacing: 10), itemBuilder: (_, i) {
        final c = cards[i];
        return Card(child: Padding(padding: const EdgeInsets.all(12), child: Column(crossAxisAlignment: CrossAxisAlignment.start, mainAxisAlignment: MainAxisAlignment.spaceBetween, children: [
          Icon(c.$3, color: Theme.of(context).colorScheme.primary),
          Text(c.$1, style: const TextStyle(fontSize: 12)),
          FittedBox(fit: BoxFit.scaleDown, alignment: Alignment.centerRight, child: Text(c.$2, style: const TextStyle(fontSize: 17, fontWeight: FontWeight.bold))),
        ])));
      }),
    ]));
  }

  Widget _products() => _genericList('/api/v1/products', (m) => [
    m['name'] ?? '', '${m['stock'] ?? 0} ${m['unit'] ?? ''}',
    'عمده: ${rial(m['wholesale_price'])}', 'خرده: ${rial(m['sell_price'])}'
  ]);
  Widget _customers() => _genericList('/api/v1/customers', (m) => [
    m['name'] ?? '', m['phone'] ?? '', 'مانده: ${rial(m['balance'])}'
  ]);
  Widget _sales() => _genericList('/api/v1/sales', (m) => [
    'فاکتور شماره ${m['id']}', m['customer_name'] ?? '',
    'مبلغ: ${rial(m['total'])}', 'باقی‌مانده: ${rial(m['remaining'])}', m['created_at'] ?? ''
  ]);

  Widget _genericList(String path, List<String> Function(Map<String, dynamic>) fields) {
    final items = listAt(path);
    if (items.isEmpty) return _empty('اطلاعاتی برای نمایش وجود ندارد یا هنوز دریافت نشده است.');
    return RefreshIndicator(onRefresh: refreshAll, child: ListView.separated(
      padding: const EdgeInsets.all(12), itemCount: items.length,
      separatorBuilder: (_, __) => const Divider(height: 1),
      itemBuilder: (_, i) {
        final m = Map<String, dynamic>.from(items[i] as Map);
        final lines = fields(m);
        return ListTile(title: Text(lines.first, style: const TextStyle(fontWeight: FontWeight.w600)), subtitle: Text(lines.skip(1).where((s) => s.isNotEmpty).join('\n')), isThreeLine: lines.length > 2);
      },
    ));
  }

  Widget _empty(String message) => Center(child: Padding(padding: const EdgeInsets.all(24), child: Text(message, textAlign: TextAlign.center)));
}
