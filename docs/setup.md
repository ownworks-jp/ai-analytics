# 動かし方と設定

[README](../README.md) に戻る

## 手元で試す（AIを呼ばない・費用なし）
    docker build -t ai-analytics-demo .
    docker run --rm -e LLM_MODE=demo -e SQLITE_PATH=/tmp/history.db -e AUTH_MODE=login \
      -e ADMIN_EMAILS=admin@example.com -e SETUP_CODE=20文字以上の値 -p 127.0.0.1:8080:8080 ai-analytics-demo

http://localhost:8080/join を開き、`SETUP_CODE` の値と `ADMIN_EMAILS` のメールで登録する。サンプル表示の返答は固定で、AIの精度を示すものではない。

テスト: `pip install -r requirements-dev.txt` のあと `python -m pytest`

## 手元で本物のClaudeを試す（Claude Codeを裏で使う）
    powershell -ExecutionPolicy Bypass -File run-local.ps1

http://localhost:8095 を開く。Vertex AIの代わりに、PCに入っているClaude Codeを `claude -p` で呼ぶ。
自分のログインで動くので**自分だけの試運転用**。ほかの人には使わせず、Cloud Runでは起動しないようにしてある。
記録は `%LOCALAPPDATA%\ai-analytics-demo\history.db` に残る。

## ログイン
`AUTH_MODE` で必ず選ぶ。設定がなければ起動しない。

- `login`: ログイン画面を使う。どのクラウドでも同じ
- `iap`: Google CloudのIAPに任せる
- `local`: ログインなしで、全員が管理者。`run-local.ps1` が設定する。サーバーを `127.0.0.1` だけで待ち受けるときに使う。クラウドでは起動せず、ほかのPCからの接続も拒む

`login` の始め方:
1. `ADMIN_EMAILS` に最初の管理者のメール、`SETUP_CODE` に推測されない20文字以上の値を設定して起動する（例: `python -c "import secrets; print(secrets.token_urlsafe(24))"`）
2. `/join` を開き、`SETUP_CODE` の値を入れて登録する。同じ値は1回しか使えない。管理者が誰も入れなくなったら、新しい値に変えて起動し直し、同じ手順で戻る
3. 管理画面の「利用者」でグループを作り、見られる表を選ぶ。2人目からは、グループの「加える」で招待リンクを作って渡す。忘れた人には再設定リンクを渡す。メールは送らない

- 公開するときは https が必須。httpで入れるのは `localhost` だけ
- `sqlite` は1台で動かすときだけ。消えないディスクに `SQLITE_PATH` を置く。複数台なら `firestore`
- 利用者がログイン方法（パスワード、Google、Microsoft）を1つ選ぶ。変えるときは再設定リンクを使う

GoogleやMicrosoftのボタンは、次を設定したときだけ出る。**模擬の提供元でのテストだけで、実物ではまだ確かめていない。** 提供元に登録する戻り先は `PUBLIC_URL` の後ろに `/auth/callback/google` か `/auth/callback/microsoft` を付けたもの。Microsoftは自社のテナントだけで、`common` などは使えない。

## データの接続先
`WAREHOUSE` で選ぶ。表と列の名前・型・説明はDBから読んでAIに渡すので、DB側の説明文が答えの質を左右する。AIに見せる列の中身は、20種類以下の区分の値と日付の範囲だけ。名前やメールなど、個人の情報らしい名前の列は値を見せない。

- `duckdb`（既定）: 同梱の架空データ
- `bigquery`: **2026-12-30に、架空データを入れた本物のBigQueryで、表の一覧、集計、マートの作成と削除、許可外の拒否をCloud Runから確かめた。** 実データの量や費用では試していない。 SELECT1文だけ、許可したテーブルだけ、1回に読む量の上限つき。実行前に、課金されない試し実行でも確かめる。`MAIN_TABLE` に、定義の集計式が対象にする明細の表を `プロジェクト.データセット.テーブル` で書く。サービスアカウントには、見せるデータセットの閲覧（`roles/bigquery.dataViewer`）と `roles/bigquery.jobUser` だけを付ける。マートを使うなら、専用の空のデータセットを作って `BIGQUERY_MART_DATASET` に書き、そこにだけ `roles/bigquery.dataEditor` を付ける

質問の答えでは集計結果をAIに渡す。個人の情報が入った表は、許可するテーブルに入れない。

## Cloud Runで動かす
**2026-12-30に、`AUTH_MODE=login` と架空データで1回デプロイし、画面、管理者の登録、ログイン、Firestoreへのログイン情報の保存を確かめた。** Claude（利用枠が0のため）、定期更新、IAPはまだ確かめていない。確かめたあと、サービスは消した。
IAPは、プロジェクトが組織に入っていないと使えない。個人のプロジェクトでは `AUTH_MODE=login` と `--allow-unauthenticated` で出し、`SETUP_CODE` も設定する。新しいプロジェクトではClaudeの利用枠が0のことがあり、増加の申請が要る。

ClaudeはVertex AI経由で呼ぶ。サービスアカウントで認証するのでAPIキーは要らない。利用者の確認はIAP、記録はFirestore。

事前に、Vertex AIのModel Gardenで使うClaudeモデルを有効にする（既定の Claude Opus 5.6 は30日間のデータ保持が条件）。

    PROJECT=自分のプロジェクトID
    NUMBER=$(gcloud projects describe $PROJECT --format='value(projectNumber)')
    REGION=asia-northeast1
    SA=ai-analytics-demo@$PROJECT.iam.gserviceaccount.com

    gcloud services enable run.googleapis.com cloudbuild.googleapis.com artifactregistry.googleapis.com \
      aiplatform.googleapis.com firestore.googleapis.com iap.googleapis.com --project $PROJECT
    gcloud firestore databases create --location=$REGION --project $PROJECT   # すでにあれば不要
    gcloud firestore indexes composite create --collection-group=ai_analytics_chats --project $PROJECT \
      --field-config=field-path=asked_by,order=ascending --field-config=field-path=created_at,order=descending
    gcloud iam service-accounts create ai-analytics-demo --project $PROJECT
    for ROLE in roles/aiplatform.user roles/datastore.user; do
      gcloud projects add-iam-policy-binding $PROJECT --member=serviceAccount:$SA --role=$ROLE
    done

    gcloud run deploy ai-analytics-demo --source . --project $PROJECT --region $REGION \
      --service-account $SA --no-allow-unauthenticated --iap --memory 1Gi --max-instances 2 --timeout 600 \
      --set-env-vars "AUTH_MODE=iap,GOOGLE_CLOUD_PROJECT=$PROJECT,VERTEX_REGION=global,ADMIN_EMAILS=管理者のメール,IAP_AUDIENCE=/projects/$NUMBER/locations/$REGION/services/ai-analytics-demo"

このあと、IAPのサービスエージェントに `roles/run.invoker` を、使う人に「IAPで保護されたウェブアプリ ユーザー」を付ける。
手順: https://docs.cloud.google.com/run/docs/securing/identity-aware-proxy-cloud-run

### 保存先
Cloud Runの中のファイルは再起動で消えるので、何も置かない。質問と回答、評価、定義、ダッシュボード、メモリ、利用者はFirestore、マートの中身はBigQueryに置く。

自分の質問の履歴は、上の索引（`asked_by` と `created_at`）を使って取り出す。`FIRESTORE_COLLECTION` を変えたときは、`--collection-group` も同じ名前にする。索引がない間は、全員の新しい300件の中から探すので欠けることがあり、サーバーの記録に注意が出る。この項目がない前の版の記録は、索引ができると履歴に出なくなる（管理画面には残る）。**本物のFirestoreではまだ確かめていない。**

### 定期更新
Cloud Runでは画面のサーバーがいつも動いているとは限らないので、同じイメージのジョブを外から動かす。**実際のCloud Runではまだ確かめていない。**

    IMAGE=$(gcloud run services describe ai-analytics-demo --project $PROJECT --region $REGION --format='value(spec.template.spec.containers[0].image)')
    gcloud run jobs create ai-analytics-refresh --image $IMAGE --project $PROJECT --region $REGION --service-account $SA \
      --command python --args=-m,app.refresh --set-env-vars "画面のサーバーと同じ GOOGLE_CLOUD_PROJECT、STORE_MODE=firestore、WAREHOUSE、BIGQUERY_* の値"

このジョブをCloud Schedulerで1時間ごと（毎時0分）に動かす。時刻が来たダッシュボードだけを更新する。AIは呼ばない。
手元やサーバー1台で動かすときは要らない。サーバーが動いている間、時刻が来れば更新する。

## 環境変数
| 環境変数 | 意味 | 既定 |
|---|---|---|
| `LLM_MODE` | `vertex` / `claude_code`（手元専用） / `demo` | `vertex` |
| `CLAUDE_MODEL` | 既定のモデルID。定義の改善提案は、いつもこのモデルで作る | `claude-opus-5-6` |
| `CLAUDE_MODELS` | 質問画面で選べるモデルID（カンマ区切り）。Vertex AIでは、Model Gardenで有効にしたものだけを書く | なし（選択欄は出ず、既定のモデルだけ） |
| `AI_BUDGET_USD` | AIの利用額の上限（ドル）。累計で数え、達しそうならAIを呼ばない。Vertex AIで使うときだけ働く | なし（止めない） |
| `STORE_MODE` | `firestore` / `sqlite` | Cloud Runでは `firestore` |
| `WAREHOUSE` | `duckdb` / `bigquery` | `duckdb` |
| `MAIN_TABLE` | 定義の集計式が対象にする、1行1件の明細の表 | `orders`（`bigquery` では必須） |
| `BIGQUERY_TABLES` | 見せてよいテーブル（カンマ区切り。`プロジェクト.データセット.*` も可） | なし（必須） |
| `BIGQUERY_MART_DATASET` | マートの置き場所（`プロジェクト.データセット`）。`BIGQUERY_TABLES` とは別のデータセットにする | なし（マートを作らない） |
| `BIGQUERY_PROJECT` / `BIGQUERY_LOCATION` | 集計を実行するプロジェクトと場所 | `GOOGLE_CLOUD_PROJECT` / 自動 |
| `BIGQUERY_MAX_GB` / `BIGQUERY_TIMEOUT_SEC` | 1回に読む量（GB）と時間（秒）の上限 | 1 / 30 |
| `BIGQUERY_TIMEZONE` | 時刻つきの列を日付にするときの時間帯 | `Asia/Tokyo` |
| `AUTH_MODE` | `login` / `iap` / `local`（手元専用） | なし（必須） |
| `ADMIN_EMAILS` | `iap`: 管理画面を見られる人。`login`: 最初の管理者になれる人（カンマ区切り） | なし |
| `SETUP_CODE` | `login`: 最初の管理者の登録に使う、1回限りの値 | なし |
| `IAP_AUDIENCE` | `iap`: IAPの署名の宛先 | なし（`iap` では必須） |
| `PUBLIC_URL` | 公開しているURL（`https://example.com`）。Google・Microsoftか `MCP_HTTP=on` を使うとき。手元では `http://localhost:8095` の形 | なし |
| `MCP_HTTP` | `on` でログイン付きのMCPを開く。`AUTH_MODE=login` のときだけ | `off` |
| `GOOGLE_CLIENT_ID` / `GOOGLE_CLIENT_SECRET` | Googleでのログイン | なし |
| `MICROSOFT_CLIENT_ID` / `MICROSOFT_CLIENT_SECRET` / `MICROSOFT_TENANT_ID` | Microsoftでのログイン。テナントIDはGUID | なし |
