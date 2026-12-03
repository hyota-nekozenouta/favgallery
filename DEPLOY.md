# FavGallery — Railway + Cloudflare デプロイガイド

## 概要

FavGallery（favgallery・旧名 Archive / xlikes-viewer、2026-06-10 リネーム）を Railway に WEB アプリとしてデプロイし、Cloudflare でカスタムドメインを設定する手順。

## 前提

- Railway アカウント（railway.app）
- Cloudflare アカウント（カスタムドメインを管理している）
- GitHub リポジトリ（あなたの fork / clone。アプリ一式がリポ直下にある）

---

## 1. Railway デプロイ

### 1-1. プロジェクト作成

1. Railway ダッシュボード（railway.app）→ **New Project** → **Deploy from GitHub repo**
2. あなたの `favgallery` リポジトリを選択
3. **Root Directory** はデフォルト（リポルート）のまま
   （`railpack.json` / `Procfile` / `pyproject.toml` / `uv.lock` がリポ直下にある。`src/` はその下のパッケージ。
   ここを `src` にすると `railpack.json` / `Procfile` が見つからずビルドが壊れる）

### 1-2. ビルド設定

Railway は **Railpack**（Nixpacks の後継ビルダー）で自動ビルドする。Root Directory 直下を解析し、
`.python-version` / `pyproject.toml` から Python + uv を検出して、**`uv sync --locked`**（`uv.lock` で固定された
依存）をインストールし、起動コマンドは `Procfile` の `web:` 行を使う。

- **依存の正典は `pyproject.toml` + `uv.lock`**。依存を足したら `uv lock` で `uv.lock` を更新すること
  （`uv sync --locked` は lock がズレているとビルドが失敗する＝ズレを早期に検知できる）。
- **システムパッケージ（ffmpeg 等）は `railpack.json` の `deploy.aptPackages` で追加する**（gallery-dl が
  実行時に ffmpeg を呼ぶため。動画の取りこぼし・画質低下を防ぐ）。
- `nixpacks.toml` は使わない（Railpack は読まない）。誤って置くと実態とズレて混乱の元になる。

> Docker で動かしたい場合はリポジトリ同梱の `Dockerfile` / `docker-compose.yml` が使える（Railway は Railpack を使うため Dockerfile 不要）。

### 1-3. ボリューム設定（メディアデータ永続化）

1. Railway プロジェクト → **Volumes** → **Add Volume**
2. Mount Path: `/data`

> **注意**: ボリュームを付けないとコンテナ再起動でメディアデータが消える。

### 1-4. 環境変数の設定

Railway ダッシュボード → **Variables** タブで以下を設定する:

| 変数名 | 値 | 説明 |
|-------|-----|------|
| `FAVGALLERY_USER` | （ユーザー名） | Basic 認証のユーザー名 |
| `FAVGALLERY_PASSWORD` | （パスワード） | Basic 認証のパスワード（強いパスワードを使うこと） |
| `FAVGALLERY_SESSION_SECRET` | （32 文字以上の乱数・任意） | ログインの維持（署名つき cookie）の鍵 |
| `FAVGALLERY_LIBRARY_ROOT` | `/data/library` | メディアライブラリの保存先（ボリューム内） |
| `R2_ACCOUNT_ID` | （Cloudflare アカウント ID） | R2 ストレージ用。4 変数すべて揃って初めて R2 が有効になる |
| `R2_ACCESS_KEY_ID` | （R2 アクセスキー ID） | 同上 |
| `R2_SECRET_ACCESS_KEY` | （R2 シークレットアクセスキー） | 同上 |
| `R2_BUCKET_NAME` | （R2 バケット名） | 同上 |
| `GALLERY_DL_COOKIES` | （cookies.txt の中身） | X 同期用。起動時に cookies.txt へ書き出される（§5 参照） |

> `FAVGALLERY_USER` と `FAVGALLERY_PASSWORD` のどちらかが空の場合、認証なしで動作する。
> 本番環境では必ず両方を設定すること。

> `FAVGALLERY_SESSION_SECRET` を入れると、Basic 認証が一度通った端末に署名つき cookie（HttpOnly・SameSite=Lax・400 日・使うたびに延長）を置き、以後はダイアログなしで通る。
> 値は自分の端末で `python -c "import secrets; print(secrets.token_urlsafe(48))"` で作って貼る（リポジトリやチャットに書かない）。
> 空または 32 文字未満なら cookie は出さず、今までどおり毎回 Basic 認証になる。値を入れ替える・`FAVGALLERY_PASSWORD` を変えると、全端末の cookie が無効になる。

> 旧名 `ARCHIVE_USER` / `ARCHIVE_PASSWORD` / `ARCHIVE_LIBRARY_ROOT` も fallback として動作する
> （2026-06-10 リネーム後方互換。新名が設定されていれば新名が優先）。Railway の env 張り替えは
> 任意のタイミングで安全に実施できる。

> `R2_*` 4 変数はいずれか 1 つでも欠けると R2 保存が無音で無効化され、メディアはボリュームにのみ
> 保存される。漫画アップロードや同期メディアを R2 に保存するなら 4 つすべて設定すること。

`PORT` は Railway が自動で注入するので設定不要。

### 1-5. デプロイ確認

デプロイ完了後、Railway が発行した URL（例: `https://<サービス名>-xxxx.up.railway.app`）にアクセス。
Basic 認証のダイアログが表示されれば成功。

---

## 2. Cloudflare カスタムドメイン設定

### 2-1. Railway 側でカスタムドメインを追加

1. Railway プロジェクト → **Settings** → **Networking** → **Add Custom Domain**
2. 使用するドメイン（例: `favgallery.example.com`）を入力
3. Railway が CNAME レコードの向き先を表示する（例: `xyz.railway.app`）

### 2-2. Cloudflare DNS 設定

1. Cloudflare ダッシュボード → 対象ドメイン → **DNS** タブ
2. **Add Record**:
   - Type: `CNAME`
   - Name: `favgallery`（サブドメイン部分）
   - Target: Railway が指示した CNAME ターゲット
   - Proxy status: **Proxied（オレンジ雲）** に設定（Cloudflare 経由になる）

### 2-3. SSL/TLS 設定

Cloudflare の SSL/TLS モードを確認する:

- **Full (strict)** 推奨: Cloudflare ↔ Railway 間も暗号化
- Railway は自動で TLS 証明書を発行するので **Full (strict)** で問題なし

設定: Cloudflare → **SSL/TLS** → **Overview** → **Full (strict)** を選択

### 2-4. 動作確認

`https://favgallery.example.com` にアクセスして Basic 認証が表示されることを確認する。

---

## 3. データの取り込み（初回）

メディアの取得はすべて **アプリ内で完結** する（gallery-dl をサーバープロセス内で実行）。
別途デスクトップアプリやファイル転送は不要。

1. デプロイ後、ブラウザでアクセスして Basic 認証でログインする
2. ⚙ 設定 → 🔑 で X の `cookies.txt`（Netscape 形式）を貼り付ける（§5 参照）
3. 同期ボタンを押すと、いいねメディアが取り込まれてボリューム（+ 任意で R2）に保存される

> 既存のライブラリをサーバーへ移行したい場合は、Railway CLI（`railway run --service favgallery rsync -avz ./data/library/ /data/library/`）や
> SSH（有料プラン）でボリューム `/data/library` へファイルを転送できる。

---

## 4. ffmpeg について

- Railway（Linux）: `railpack.json` の `deploy.aptPackages` で `ffmpeg` を apt からインストール
- Docker: `Dockerfile` で `ffmpeg` を apt からインストール
- ローカル: PATH に `ffmpeg` があれば gallery-dl が自動利用する（画像のみなら無くても可・一部の動画でのみ必要）

---

## 5. cookies.txt について

gallery-dl による X(Twitter) アクセスには `cookies.txt` が必要。

**保存場所**: `cookies.txt` は `FAVGALLERY_LIBRARY_ROOT` 直下（例: `/data/library/cookies.txt`）に
DB と並んで置かれる。**ボリューム内なので再デプロイしても消えない**。
（旧バージョンは `library_root` の一つ上＝`/data/cookies.txt` に置いており、ボリュームの外だったため
再デプロイのたびに消えていた。起動時に旧パスへ残っていれば新パスへ自動移行する。）

**推奨（Railway）**: アプリ内 UI（⚙ 設定 → 🔑 cookies を設定 / 更新）で貼り付ける。
ボリュームに永続するので、失効しても再デプロイ不要でこの画面から貼り替えれば復旧する。
失効時に出る赤バナーはタップすると直接この設定モーダルが開く（同期失敗時は verify で裏取りし、
一過性の失敗なら控えめな通知のみ表示する / 2026-06-10）。

**代替（初期プロビジョニング）**: `GALLERY_DL_COOKIES` 環境変数に cookies.txt の中身を貼り付ける。
起動時、`cookies.txt` が**無いときだけ**この内容で書き出される（既存は上書きしない）。
一度 UI で設定すれば以降は env を更新しなくてよい。

---

## ローカルでの動作確認

ローカルでは Docker（`docker compose up --build`）か、uv で直接起動して確認できる
（本番の Railway は Railpack でビルドする）:

```bash
cd favgallery

# 依存をインストール
uv sync

# 起動（認証あり・ポート 8000）
FAVGALLERY_USER=admin FAVGALLERY_PASSWORD=mysecretpassword \
  PYTHONPATH=src uv run uvicorn favgallery.server:app --host 0.0.0.0 --port 8000

# ブラウザで http://localhost:8000 にアクセス → Basic 認証ダイアログが表示される
```

> Windows PowerShell では行頭の `VAR=値` 形式が使えない。`$env:FAVGALLERY_USER="admin"` のように
> 事前に設定してから `uv run ...` を実行する。
