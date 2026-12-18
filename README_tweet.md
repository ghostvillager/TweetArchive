# Tweet Archive — PC直接管理版

拡張機能ではなく、**PC上のウィンドウで直接 urls.txt に書き込む**形に整理しました。

## 使い方

1. このフォルダに移動
2. `管理.bat` をダブルクリック（または `python make_urls_txt.py`）
3. フォルダを選んでURLを追加 → 自動で `urls.txt` / `catalog.json` が保存される
4. 取得・公開:
   ```
   python tweet_archive.py
   ```
   （wrangler ログイン済みなら自動デプロイ）

すでに取得済みの場合はフォルダだけ反映:
```
python folder_from_urls.py
wrangler pages deploy archive --project-name tweet-archive-cgv --commit-dirty=true
```

## ファイル

| ファイル | 内容 |
|---------|------|
| `make_urls_txt.py` | ウィンドウ形式のURL・フォルダ管理（直接書き込み） |
| `管理.bat` | 上記を起動 |
| `folder_from_urls.py` | 既存データにフォルダを反映 |
| `tweet_archive.py` | 取得〜folders.json生成〜デプロイ（フォルダ対応強化） |
| `archive_index_folders.html` | フォルダボタン付きビューア |

## 遠隔閲覧

データは Cloudflare Pages（CDN）上にあるので、大阪・新潟などどこからでも同じURLで見られます。  
VPNで別地域に切り替えて開けば遠隔テストになります。

スマホはブラウザで Pages URL を開き「ホーム画面に追加」でアプリのように使えます。

## APK作成.bat について

既存の `APK作成.bat` は Flutter の Boundless Black 2 用です。  
ツイートアーカイブ用の WebView APK が必要な場合は別途作成できます（中身は Pages URL を開くだけ）。
