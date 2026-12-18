import 'dart:async';
import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:webview_flutter/webview_flutter.dart';

void main() {
  runApp(const MyApp());
}

class MyApp extends StatelessWidget {
  const MyApp({super.key});

  @override
  Widget build(BuildContext context) {
    return MaterialApp(
      title: 'Tweet Archive',
      theme: ThemeData(
        colorScheme: ColorScheme.fromSeed(seedColor: Colors.blueGrey),
        useMaterial3: true,
      ),
      home: const ArchiveViewer(),
    );
  }
}

class ArchiveViewer extends StatefulWidget {
  const ArchiveViewer({super.key});

  @override
  State<ArchiveViewer> createState() => _ArchiveViewerState();
}

class _ArchiveViewerState extends State<ArchiveViewer> {
  late final WebViewController _controller;
  final GlobalKey<ScaffoldState> _scaffoldKey = GlobalKey<ScaffoldState>();

  static const String archiveUrl =
      'https://my-tweet-archive-cgv.pages.dev/?app=1';

  List<String> _folders = const ['すべて'];
  String _currentPath = '';
  bool _loadingFolders = false;
  Timer? _folderPoll;
  int _folderRetries = 0;

  @override
  void initState() {
    super.initState();
    _controller = WebViewController()
      ..setJavaScriptMode(JavaScriptMode.unrestricted)
      ..setBackgroundColor(const Color(0xFFF0F0F0))
      ..setNavigationDelegate(
        NavigationDelegate(
          onPageFinished: (_) {
            _folderRetries = 0;
            _refreshFolders();
            _folderPoll?.cancel();
            _folderPoll = Timer.periodic(const Duration(milliseconds: 1200), (t) {
              _folderRetries++;
              _refreshFolders();
              if (_folderRetries >= 8 || _folders.length > 1) {
                t.cancel();
              }
            });
          },
        ),
      )
      ..loadRequest(Uri.parse(archiveUrl));
  }

  @override
  void dispose() {
    _folderPoll?.cancel();
    super.dispose();
  }

  String _jsStringResult(Object? raw) {
    if (raw == null) return '{}';
    var s = raw.toString();
    if (s.startsWith('"') && s.endsWith('"')) {
      try {
        s = jsonDecode(s) as String;
      } catch (_) {
        s = s.substring(1, s.length - 1).replaceAll(r'\"', '"');
      }
    }
    return s;
  }

  Future<void> _refreshFolders() async {
    if (!mounted) return;
    setState(() => _loadingFolders = true);
    try {
      final raw = await _controller.runJavaScriptReturningResult(r'''
(function () {
  try {
    if (window.TweetArchive && typeof window.TweetArchive.getFolders === "function") {
      return window.TweetArchive.getFolders();
    }
    var names = [];
    try {
      if (typeof all !== "undefined" && Array.isArray(all)) {
        all.forEach(function (it) {
          var f = (typeof assignments !== "undefined" && assignments && assignments[it.id]) || it.folder || "未分類";
          if (f && names.indexOf(f) < 0) names.push(f);
        });
      }
    } catch (e) {}
    names.sort();
    var cur = (typeof currentPath !== "undefined") ? (currentPath || "") : "";
    return JSON.stringify({ folders: names, current: cur, count: (typeof all !== "undefined" && all) ? all.length : 0 });
  } catch (e) {
    return JSON.stringify({ folders: [], current: "", error: String(e) });
  }
})()
''');

      final decoded = _jsStringResult(raw);
      final map = jsonDecode(decoded) as Map<String, dynamic>;
      final list =
          (map['folders'] as List?)?.map((e) => e.toString()).toList() ?? [];
      final cur = (map['current'] ?? '').toString();
      if (!mounted) return;
      setState(() {
        _folders = ['すべて', ...list.where((e) => e.isNotEmpty)];
        _currentPath = cur;
        _loadingFolders = false;
      });
    } catch (_) {
      if (!mounted) return;
      setState(() => _loadingFolders = false);
    }
  }

  Future<void> _selectFolder(String name) async {
    final path = name == 'すべて' ? '' : name;
    final encoded = jsonEncode(path);
    await _controller.runJavaScript('''
(function () {
  try {
    if (window.TweetArchive && window.TweetArchive.setFolder) {
      window.TweetArchive.setFolder($encoded);
    } else {
      currentPath = $encoded;
      if (typeof renderMenu === "function") renderMenu();
      if (typeof render === "function") render();
    }
  } catch (e) {}
})();
''');
    if (!mounted) return;
    setState(() => _currentPath = path);
    _scaffoldKey.currentState?.closeDrawer();
  }

  Future<void> _deleteFolder(String name) async {
    if (name == 'すべて' || name.isEmpty) return;
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('フォルダを削除'),
        content: Text('「$name」を削除しますか？\n中のツイートも消えます。'),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('キャンセル')),
          TextButton(
            onPressed: () => Navigator.pop(ctx, true),
            style: TextButton.styleFrom(foregroundColor: Colors.red),
            child: const Text('削除'),
          ),
        ],
      ),
    );
    if (ok != true) return;

    final encoded = jsonEncode(name);
    await _controller.runJavaScript('''
(function () {
  try {
    if (window.TweetArchive && window.TweetArchive.deleteFolder) {
      window.TweetArchive.deleteFolder($encoded);
    }
  } catch (e) {}
})();
''');
    // 削除後は「すべて」に戻す
    await Future<void>.delayed(const Duration(milliseconds: 400));
    await _selectFolder('すべて');
    await _refreshFolders();
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      key: _scaffoldKey,
      appBar: AppBar(
        title: Text(
          _currentPath.isEmpty ? 'Tweet Archive' : _currentPath,
        ),
      ),
      drawer: Drawer(
        child: SafeArea(
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              const Padding(
                padding: EdgeInsets.fromLTRB(16, 12, 16, 4),
                child: Text(
                  'メニュー',
                  style: TextStyle(fontSize: 18, fontWeight: FontWeight.bold),
                ),
              ),
              ListTile(
                leading: const Icon(Icons.refresh),
                title: const Text('更新'),
                subtitle: const Text('最新状態を取得'),
                onTap: () async {
                  _scaffoldKey.currentState?.closeDrawer();
                  await _controller.runJavaScript(
                    'try{ if(window.TweetArchive) window.TweetArchive.reload(); else location.reload(); }catch(e){ location.reload(); }',
                  );
                  await Future<void>.delayed(const Duration(milliseconds: 600));
                  await _refreshFolders();
                },
              ),
              const Divider(height: 1),
              Padding(
                padding: const EdgeInsets.fromLTRB(16, 12, 8, 4),
                child: Row(
                  children: [
                    const Expanded(
                      child: Text(
                        'フォルダ（長押しで削除）',
                        style: TextStyle(
                          fontSize: 14,
                          fontWeight: FontWeight.w600,
                          color: Colors.black54,
                        ),
                      ),
                    ),
                    IconButton(
                      tooltip: 'フォルダ一覧を再取得',
                      icon: _loadingFolders
                          ? const SizedBox(
                              width: 18,
                              height: 18,
                              child: CircularProgressIndicator(strokeWidth: 2),
                            )
                          : const Icon(Icons.folder_open, size: 20),
                      onPressed: _loadingFolders ? null : _refreshFolders,
                    ),
                  ],
                ),
              ),
              Expanded(
                child: _folders.isEmpty
                    ? const Center(child: Text('フォルダなし'))
                    : ListView.builder(
                        itemCount: _folders.length,
                        itemBuilder: (context, index) {
                          final name = _folders[index];
                          final path = name == 'すべて' ? '' : name;
                          final selected = path == _currentPath;
                          final indent =
                              name == 'すべて' ? 0 : name.split('/').length - 1;
                          return ListTile(
                            dense: true,
                            selected: selected,
                            selectedTileColor: const Color(0xFFCCE8FF),
                            contentPadding: EdgeInsets.only(
                              left: 16.0 + indent * 12.0,
                              right: 4,
                            ),
                            leading: Icon(
                              name == 'すべて' ? Icons.inbox : Icons.folder,
                              size: 20,
                              color: selected ? Colors.blue : Colors.black54,
                            ),
                            title: Text(
                              name == 'すべて' ? 'すべて' : name.split('/').last,
                              overflow: TextOverflow.ellipsis,
                            ),
                            subtitle: name.contains('/')
                                ? Text(
                                    name,
                                    maxLines: 1,
                                    overflow: TextOverflow.ellipsis,
                                    style: const TextStyle(fontSize: 11),
                                  )
                                : null,
                            trailing: name == 'すべて'
                                ? null
                                : IconButton(
                                    icon: const Icon(Icons.delete_outline, size: 20, color: Colors.redAccent),
                                    tooltip: 'フォルダを削除',
                                    onPressed: () => _deleteFolder(name),
                                  ),
                            onTap: () => _selectFolder(name),
                            onLongPress: name == 'すべて' ? null : () => _deleteFolder(name),
                          );
                        },
                      ),
              ),
            ],
          ),
        ),
      ),
      body: WebViewWidget(controller: _controller),
    );
  }
}
