// 画面の言葉の切り替え。対象はメニューと説明、決まった案内文だけ。質問、AIの返事、データの中身は訳さない。
// 日本語の文がそのまま見出しになる。{} には値が順に入る。語順が変わるときは {0} {1} と書く。ここにない文は日本語のまま出る
const EN = {
  'AI分析': 'AI Analytics', '管理 | AI分析': 'Admin | AI Analytics', 'ダッシュボード | AI分析': 'Dashboards | AI Analytics', 'データソース | AI分析': 'Data sources | AI Analytics',
  '質問 | AI分析': 'Questions | AI Analytics', '登録 | AI分析': 'Sign up | AI Analytics', 'ログイン | AI分析': 'Log in | AI Analytics', 'メモリ | AI分析': 'Memory | AI Analytics', ' | AI分析': ' | AI Analytics',
  '質問': 'Questions', 'データソース': 'Data sources', 'メモリ': 'Memory', '管理': 'Admin', 'ダッシュボード': 'Dashboards', '＋ 新しく作る': '+ New dashboard', '共有': 'Share', 'ログアウト': 'Log out', '画面の切り替え': 'Pages',
  '、': ', ', '　': '  ', '（{}）': ' ({})', '{}（{}）': '{} ({})', '{}　{}': '{}  {}', '（なし）': '(none)', 'なし': 'None', 'まだ': 'Not yet', 'まだありません。': 'Nothing yet.', '理由: ': 'Reason: ',
  '処理できませんでした': 'Something went wrong', '確認してください': 'Please check', '実行したSQL': 'SQL that was run', '使うAIモデル': 'AI model', '取り消す': 'Undo', 'メモリに入れました': 'Saved to memory', '仮': 'Assumed',
  // 質問
  '新しい質問': 'New question', 'これまでの質問': 'Past questions', '条件を作成中': 'Preparing conditions', '条件の確認待ち': 'Waiting for your OK', '集計中': 'Running', '答えられなかった': 'Could not answer', '失敗': 'Failed',
  '例: 売上の推移と、その背景は？': 'e.g. How have sales changed, and why?', '質問する': 'Ask', '何を調べますか？': 'What would you like to know?',
  '集計の前に条件を確認します。質問と回答は記録され、管理者が見ます。': 'You confirm the conditions before anything runs. Questions and answers are recorded and visible to admins.',
  'サンプルの質問（AIは呼ばず、決まった返答を表示）': 'Sample questions (fixed replies, no AI call)', '質問の例': 'Example questions', '使えるデータ': 'Available data',
  '質問を読み、集計の条件を考えています': 'Reading your question and working out the conditions', '回答に誤りがないか調べています': 'Checking the answer for mistakes', '内訳を調べ、回答をまとめています': 'Looking into the breakdown and writing the answer', '集計しています': 'Running the query',
  '例: キャンセルも含めて': 'e.g. Include cancelled orders', '条件の修正': 'Change the conditions', '条件を直す': 'Change conditions', '条件を直しています': 'Updating the conditions', 'この条件で集計してよいですか？': 'Run with these conditions?',
  ' は、質問になかったためAIが仮に決めた条件です。集計のあと、同じ定義で内訳も調べます。': ' marks conditions the AI assumed because your question did not say. After running, it also looks into the breakdown using the same definitions.',
  'この条件で集計する': 'Run with these conditions', '違うところがあれば': 'If something is off', '次に確かめること': 'What to check next', '自動チェックで気になる点は見つかりませんでした。正しさを保証するものではありません。': 'Automatic checks found nothing of concern. This does not guarantee the answer is correct.',
  '集計条件': 'Conditions', '使ったモデル: {}': 'Model: {}', '追加するダッシュボード': 'Dashboard to add to', '新しいダッシュボード': 'New dashboard', 'ダッシュボードに追加': 'Add to dashboard', '追加しました。': 'Added. ', '開く': 'Open',
  '評価のコメント': 'Comment on your rating', 'コメントを送りました。': 'Comment sent.', '評価を記録しました。': 'Rating saved.', 'コメントを送る': 'Send comment', '良かったところ（任意）': 'What was good (optional)', '違っていたところ、足りないところ（任意）': 'What was wrong or missing (optional)',
  'この回答はどうでしたか？': 'How was this answer?', '良い': 'Good', '普通': 'OK', '悪い': 'Bad',
  '売上の推移と、その背景は？': 'How have sales changed, and why?', '11月の家電の売上が落ちたのはなぜ？': 'Why did electronics sales drop in November?', 'セールは売上に効いている？': 'Do our sale events lift revenue?', '欠品が多いのはどの店舗のどのカテゴリ？': 'Which stores and categories run out of stock most?',
  'オンラインの訪問者のうち、買った人の割合は？': 'What share of online visitors buy something?',
  // グラフと表
  '{}のグラフ。同じ数字が下の表にあります': 'Chart of {}. The same numbers are in the table below', ' 変化を見やすくするため、縦軸は0から始めていません': ' The vertical axis does not start at 0, to make changes easier to see', 'データなし': 'No data', '表で見る（{}行）': 'View as table ({} rows)',
  '集計結果': 'Result', '根拠にした内訳': 'Supporting breakdowns', '同じ定義で、AIが切り口を選んで集計しました。': 'The AI chose these breakdowns, using the same definitions.', '画像をコピー': 'Copy image', '画像を保存': 'Save image', 'CSVを保存': 'Save CSV', 'CSVを保存（先頭{}行だけ）': 'Save CSV (first {} rows only)',
  '保存しました': 'Saved', 'ダウンロードしました': 'Downloaded', 'コピーしました': 'Copied', 'できませんでした。': 'That did not work. ', 'ブラウザの許可を確かめてください': 'Check your browser permissions', '画像にできませんでした': 'Could not create the image',
  // ダッシュボード
  '作りたいダッシュボード': 'Dashboard you want', '送る': 'Send', '例: 家電の担当として、毎朝、店舗ごとの売上と欠品を見たい': 'e.g. I run electronics and want to see sales and stockouts by store every morning', 'どういうダッシュボードを作りますか？': 'What kind of dashboard would you like?',
  '構成を考え、使えるマートがあるか確かめています': 'Planning the layout and checking for data marts it can reuse', '例': 'Examples', '売上の状況を毎朝確認したい': 'I want to check sales every morning', '在庫と欠品を店舗ごとに見張りたい': 'I want to watch stock and stockouts by store', 'オンラインの訪問と購入の動きを見たい': 'I want to see online visits and purchases',
  '誰が何を判断するために見るかを書くと、合った構成になります。作る前に、構成を文章で確認します。': 'Say who will use it and what they need to decide. You review the plan in writing before anything is built.',
  'いま直しています。1〜2分かかることがあります': 'Applying it now. This can take a minute or two', '変わりました': 'Changed', 'まだ変えていません。': 'Not changed yet. ', 'まだ作っていません。': 'Not built yet. ', '内容を確かめて進める': 'Review and apply',
  '配置を変える': 'Edit layout', 'この配置で保存': 'Save layout', '⠿をつかんで並べ替え、右下の角を引っぱって大きさを変えられます。保存するまで、ほかの人の画面は変わりません。': 'Drag ⠿ to reorder, or pull the bottom-right corner to resize. Nothing changes for others until you save.',
  'つかんで動かす。矢印キーでも動きます': 'Drag to move. Arrow keys also work', '「{}」を動かす': 'Move “{}”', '「{}」を外す': 'Remove “{}”', '題名': 'Title', '幅': 'Width', '1/4': '1/4', '1/3': '1/3', '半分': 'Half', '2/3': '2/3', '3/4': '3/4', '全幅': 'Full width',
  'グラフの形': 'Chart type', 'おまかせ': 'Auto', '表だけ': 'Table only', '引っぱって大きさを変える': 'Drag to resize', '題名が空の部品があります。': 'Some panels have no title.',
  '足す': 'Add', '変える': 'Change', '外す': 'Remove', '数字': 'Number', '折れ線': 'Line', '棒': 'Bar', '表': 'Table', '部品を作り、正しく動くか確かめています。1〜2分かかることがあります': 'Building the panels and checking that they work. This can take a minute or two',
  '選んだ{}つの変更をする': 'Apply {} selected', '選んだ{}つを作る': 'Build {} selected', '「{}」は、': 'For “{}”: ', '直す': 'Edit', 'を直す': ': edit', 'この変更をしてよいですか？': 'Make this change?', 'まず、これを作ります。よいですか？': 'Start with these?', '足すなら': 'Optional extras', '共通の条件': 'Shared conditions',
  'マート（集計を済ませた共通の表）: ': 'Data marts (shared, pre-aggregated tables): ', '今ある{}つを使う': 'reuse {}', '新しく{}つ作る': 'create {}', '使わない': 'none', '今あるものを使う': 'Reuse', '使わない ': 'Not used: ', '新しく作る': 'Create', 'やめる': 'Cancel',
  'いらないものはチェックを外してください。作ったあとでも足せます。': 'Untick anything you do not need. You can add more later.', 'ほかの答えは、右の会話に書いてください。': 'For any other answer, type in the chat on the right.',
  '新しい集計に失敗したため、前の結果です。': 'The latest refresh failed, so this is the previous result.', '集計できませんでした。会話で「作り直して」と頼むと直せます。': 'This could not be calculated. Ask in the chat to rebuild it.', '条件とSQL': 'Conditions and SQL', '使っているマート: ': 'Data marts used: ',
  '月': 'Mon', '火': 'Tue', '水': 'Wed', '木': 'Thu', '金': 'Fri', '土': 'Sat', '日': 'Sun', '曜': '', '{}日': 'Day {}', '時': ':00', '間隔': 'How often', 'しない': 'Off', '毎日': 'Daily', '毎週': 'Weekly', '毎月': 'Monthly', '曜日': 'Day of week', '時刻': 'Time', '決める': 'Save', '定期更新': 'Schedule',
  '定期更新なし': 'No scheduled refresh', '毎日 {}時に更新': 'Refreshes daily at {}:00', '毎週{}曜 {}時に更新': 'Refreshes every {} at {}:00', '毎月{}日 {}時に更新': 'Refreshes monthly on day {} at {}:00',
  '日本時間です。使っているマートも一緒に作り直します。更新しない設定では、開いたときに1時間より古ければ集計し直します。': 'Times are in Japan time. The data marts it uses are rebuilt too. When off, results older than an hour are recalculated when you open the dashboard.',
  '見られない': 'No access', '見るだけ': 'Can view', '編集できる': 'Can edit', '全員': 'Everyone', '相手のメールアドレス': 'Email address', '範囲': 'Access', '加える': 'Add', 'ログインできる全員': 'Everyone who can log in', 'リンク': 'Link', 'リンクをコピー': 'Copy link',
  'リンクだけでは見られません。上で選んだ人が、ログインして開けます。': 'The link alone does not give access. People you chose above can open it after logging in.',
  '今はログインなしで、このPCだけで動いています。設定は保存されますが、ほかの人が開けるのは、ログインを使う設定で公開した後です。': 'This is running without login, on this PC only. Your settings are saved, but others can open it only after it is deployed with login enabled.',
  '{} 時点': 'As of {}', '次は {}': 'Next: {}', '今すぐ更新': 'Refresh now', 'マートと部品を集計し直しています': 'Recalculating the data marts and panels', '元に戻す': 'Undo', '前回の更新でできなかったこと': 'Problems in the last refresh', '追加や変更の依頼': 'Request an addition or change',
  '例: 店舗別は外して、期間は3か月に': 'e.g. Drop the store view and use 3 months', '例: カテゴリ別の売上も追加して': 'e.g. Also add sales by category', '会話で作る・直す': 'Build and edit by chat', '削除': 'Delete', '本当に削除する': 'Really delete',
  // メモリとデータソース
  'あなたのメモリ': 'Your memory', '仕事の役割や課題、いつも見たい範囲を書いておくと、質問とダッシュボードでAIが先に読みます。毎回の説明は要りません。': 'Note your role, your goals and what you usually look at. The AI reads this first for questions and dashboards, so you need not explain it each time.',
  '会話で話したことを、AIが足すこともあります。この一覧はあなただけに表示され、管理画面には出ません。答える内容に関係するときは、AIに渡します。': 'The AI may add things you mention in chat. Only you see this list; it is not shown to admins. It is passed to the AI when relevant to your request.',
  '覚える': 'Remember', '覚えること': 'What to remember', '例: 家電の仕入れ担当。関東の店舗の欠品を減らしたい': 'e.g. I buy electronics and want fewer stockouts in the Kanto stores', '保存': 'Save', 'AIが会話から': 'By AI, from chat', '自分で': 'By you', '消す': 'Delete',
  'AIには、ここにある表と列の説明、種類の少ない列の値、日付の範囲を渡しています。集計の結果も、答えを書くためにAIへ渡します。': 'The AI is given these table and column descriptions, the values of columns with few distinct values, and date ranges. Query results are also passed to the AI so it can write answers.',
  '言葉の定義': 'Definitions', '質問にこの言葉が出たら、AIはこの計算を使います。変えるのは管理者です。': 'When a question uses one of these terms, the AI uses this calculation. Only admins can change them.', '{} の{}個の表を使っています。{}': 'Using {1} tables in {0}. {2}',
  '{}行': '{} rows', '{}列': '{} columns', '列': 'Column', '型': 'Type', '説明': 'Description', '値の例・範囲': 'Sample values or range', '（説明なし）': '(no description)', '個人の情報らしい列のため、値は見せない': 'Looks like personal data, so values are hidden',
  '足さない': 'Do not add up', '日をまたいで足さない': 'Do not add up across days', '架空の小売データ（2026年1月〜11月）です。': 'Fictional retail data (January to November 2026).', 'BigQueryのデータです。': 'Data from BigQuery.',
  // 管理
  'AIの利用額の目安: ${} / 上限 ${}（累計。達したら止まります）': 'Estimated AI spend: ${} of ${} limit (running total; AI stops at the limit)', 'AIから使える返事を得られませんでした。少し待ってから、もう一度お試しください': 'The AI did not return a usable reply. Please wait a moment and try again', 'AIの利用額が、決めた上限に達しました。続けるには、管理者が上限を上げる必要があります': 'AI spending has reached the set limit. An administrator must raise it to continue',
  'やり取り': 'Activity', '定義の改善': 'Improve definitions', 'マートと依存関係': 'Data marts and lineage', '利用者': 'User', 'すべて': 'All', '要確認': 'Needs review', '条件を直した': 'Conditions changed', '評価が悪い': 'Rated bad', '確認待ち': 'Waiting for OK', '回答済み': 'Answered', '日時': 'Time', '状態': 'Status', '検索': 'Search', '絞り込み': 'Filter',
  '質問・利用者・モデル・MCPで検索': 'Search question, user, model or MCP', '左の質問を選ぶと、経過が出ます。': 'Select a question to see its history.', '要確認 {}件': '{} to review', '評価: {}': 'Rating: {}', '{}件を表示（新しい順、最大300件から）': 'Showing {} (newest first, from the latest 300)', '当てはまるやり取りはありません。': 'No matching activity.',
  '気になる点なし': 'Nothing of concern', '（{}から。回答の文は、つないだAIの側にあり、ここには残りません）': ' (via {}. The written answer stays with the connected AI and is not kept here)', '経過': 'History',
  'AIからの改善提案': 'Suggestions from the AI', 'やり取りを読み直す': 'Re-read activity', '今の定義（セマンティックレイヤー）': 'Current definitions (semantic layer)', 'ここにない条件は、集計の前に利用者へ確認します。': 'Anything not defined here is confirmed with the user before running.', 'これまでの判断': 'Past decisions',
  '{}（{}に{}件を分析。その後の新しいやり取り {}件）': '{} ({2} analyzed at {1}; {3} new since then)', 'まだ分析していません。やり取りがたまると、開いたときに自動で分析します。': 'Not analyzed yet. Once enough activity builds up, it is analyzed when you open this page.', 'AIがやり取りを読んでいます。1分ほどかかることがあります…': 'The AI is reading the activity. This can take about a minute…',
  '{}の定義': 'Definition of {}', '{}の集計式': 'Formula for {}', '{}の単位': 'Unit of {}', '単位なし': 'No unit', 'この式は使えません: {}': 'This formula cannot be used: {}', '今の定義: ': 'Current definition: ',
  '集計式（質問画面とMCPで、AIが使います。上の文を直したら、式も合わせてください）': 'Formula (used by the AI for questions and MCP; keep it in line with the text above)', '集計式がありません。このまま採用すると文だけの定義になり、計算はAIが文から考えます。': 'No formula. If accepted as is, it becomes a text-only definition and the AI works out the calculation from the text.',
  '根拠のやり取り {}件': 'Based on {} questions', '確認した': 'Noted', '削除する': 'Delete', '採用する': 'Accept', '見送る': 'Dismiss', '判断を待っている提案はありません。': 'No suggestions waiting.', '文だけの定義（計算はAIが文から考えます）': 'Text-only definition (the AI works out the calculation)', '{} {}: {}「{}」 {}（{}）': '{} {}: {} “{}” {} ({})',
  '定義を追加': 'Add definition', '定義を変更': 'Change definition', '定義を削除': 'Delete definition', 'データの追加を検討': 'Consider adding data', '採用': 'Accepted', '見送り': 'Dismissed',
  'データマート': 'Data marts', '名前': 'Name', '1行が何か、使い道': 'What a row is, and its use', '元の表': 'Source tables', '使っているダッシュボード': 'Dashboards using it', '行数': 'Rows', '最後に作った時刻': 'Last built', '作った人': 'Created by', '依存関係': 'Lineage', 'マート': 'Data marts',
  '選ぶと、つながっているものだけが残ります。点線は、マートを通さず元の表を直接読んでいるものです。': 'Select an item to highlight what it connects to. Dotted lines read a source table directly, without a data mart.', '更新に失敗': 'Refresh failed', '使われていない': 'Unused', 'まだありません。ダッシュボードを作るときに、必要なら提案されます。': 'None yet. They are suggested when a dashboard needs one.',
  '{}　部品{}個': '{}  {} panels', '作った人がもういない': 'Creator no longer registered', 'このマートを消す': 'Delete this data mart', '本当に消す': 'Really delete', '1行を決める列': 'Columns that identify a row', '全体で1行': 'One row in total', '足してはいけない列（元の表の印とSQLから自動で判定）': 'Columns that must not be added up (worked out from source table marks and the SQL)',
  '止めると見られなくなるダッシュボード': 'Dashboards that would stop working without it', '更新に失敗した理由': 'Why the refresh failed', '使われている間は消せません。': 'Cannot be deleted while in use.', '最後の集計': 'Last calculated', '次の定期更新': 'Next scheduled refresh', '使っているマート': 'Data marts used', '直接読んでいる元の表': 'Source tables read directly', 'この表を変えると影響するもの': 'Affected if this table changes',
  '停止予告': 'Stopping soon', '{} に定期更新を止めます。使っている方は知らせてください。': 'Scheduled refresh stops on {}. If you use this, let us know.', '使っています': 'I use this', '再開する': 'Resume',
  '管理する人がいないまま更新に失敗したため、定期更新を止めました。': 'A refresh failed and no one manages this, so scheduled refresh was stopped.', '使われていなかったため、定期更新を止めました。開くとその場で集計し直します。': 'Scheduled refresh was stopped because this was not in use. It recalculates when opened.',
  '管理する人がいません。内容は保証されません。': 'No one manages this dashboard. Its contents are not guaranteed.', '自分が引き継ぐ': 'Take over', '30日で見た人': 'Viewers (30 days)', 'ダッシュボードの利用状況': 'Dashboard usage',
  '60日開かれなければ、30日後に定期更新を止めると自動で予告します。「使っています」の返事があれば止めません。止めるのは更新だけで、消しません。': 'If a dashboard is not opened for 60 days, a notice says its scheduled refresh will stop in 30 days. A reply of “I use this” cancels it. Only the refresh stops; nothing is deleted.',
  '最後に開いた日': 'Last opened', '例: 決算で年に1回使う': 'e.g. Used once a year for closing', '止めない理由': 'Reason to keep', '予告を取り消す': 'Cancel notice', '停止を予告': 'Announce stop', '「止めない」をやめる': 'Remove “always keep”', '止めない': 'Always keep', '{} に停止': 'Stops {}',
  '停止中': 'Stopped', '停止を予告中': 'Stop announced', '管理者なし': 'No manager', 'あまり使われていない': 'Rarely used', '使われている': 'In use', 'まだ開かれていない': 'Not opened yet', '管理する人がいるため、引き継げません': 'This dashboard already has a manager', '定期更新がないため、止めるものがありません': 'There is no scheduled refresh to stop', '止めない理由を書いてください': 'Enter a reason',
  // 利用者とログイン
  '管理者': 'Admin', '招待リンクを作る': 'Create invite link', 'メールアドレス': 'Email address', '役割': 'Role', 'ログイン方法': 'Login method', '登録': 'Sign up', '招待する人のメールアドレス': 'Email address to invite', 'コピー': 'Copy', 'パスワード': 'Password', '再設定リンクを作る': 'Create reset link',
  '{} さんだけに渡してください。{}まで、1回だけ使えます。この画面を閉じると、もう表示できません。': 'Give this only to {}. It works once, until {}. It cannot be shown again after you close this page.',
  'ログイン': 'Log in', '{}でログイン': 'Log in with {}', 'https で開いてください。このままではログインできません。': 'Open this page over https. You cannot log in otherwise.', 'パスワードを忘れたときは、管理者に再設定リンクを頼んでください。': 'Forgot your password? Ask an admin for a reset link.',
  'このアカウントは登録されていません。先に招待リンクを開いて登録してください。': 'This account is not registered. Open your invite link first.', '登録できませんでした。リンクが使えないか、別の利用者が使っているアカウントです。': 'Could not sign up. The link is not valid, or another user already uses this account.',
  'ログインできませんでした。もう一度お試しください。招待や再設定の途中だったときは、リンクを開き直してください。': 'Could not log in. Please try again. If you were using an invite or reset link, open it again.',
  '招待や再設定のリンクは、もう一度開き直してください。初めて設定する管理者は、初期設定コードを入れてください。': 'Open your invite or reset link again. If you are the first admin, enter the setup code.', '初期設定コード': 'Setup code', '次へ': 'Next', '新しいパスワード（12文字以上）': 'New password (12+ characters)', 'もう一度': 'Repeat password', '登録する': 'Sign up',
  '最初の管理者の登録': 'Register the first admin', '利用者の登録': 'Sign up', 'ログイン方法の再設定': 'Reset login method', '2つのパスワードが違います': 'The passwords do not match',
  // サーバーから届く、決まった文
  '見つかりません': 'Not found', 'ログインが必要です。画面を開き直してください': 'Please log in. Reload the page', 'メールかパスワードが違います': 'Wrong email or password', '管理者だけが見られます': 'Admins only', '画面から操作してください': 'Please use the app screens', 'この質問はすでに処理されています': 'This question has already been processed',
  '回答が出てから評価できます': 'You can rate once there is an answer', 'AIから使える回答を得られませんでした。少し待ってから、もう一度お試しください。': 'The AI did not return a usable answer. Please wait a moment and try again.', 'AIから使える返事を得られませんでした。少し待ってから、もう一度お試しください': 'The AI did not return a usable reply. Please wait a moment and try again',
  '集計に失敗しました。聞き方を変えて、もう一度お試しください。': 'The query failed. Please rephrase and try again.', 'いま分析しています。少し待ってから開き直してください': 'Analysis is running. Please reload in a moment', 'AIから提案を得られませんでした。少し待ってから、もう一度お試しください': 'The AI returned no suggestions. Please wait a moment and try again', 'この提案はすでに処理されています': 'This suggestion has already been handled',
  'このモデルは選べません。画面を開き直してください': 'This model is not available. Reload the page', '見つかりません。消されたか、共有されていないダッシュボードです': 'Not found. The dashboard was deleted or is not shared with you', '見るだけの共有なので、変えられません': 'You have view-only access', '作った人だけができます': 'Only the creator can do this',
  'この構成はすでに処理されています。開き直してください': 'This plan has already been handled. Reload the page', '作るものを1つ以上選んでください': 'Select at least one item', 'これより前の状態はありません': 'Nothing to undo', '部品は{}個までです': 'Up to {} panels', 'マートを作れませんでした。{}': 'Could not create the data mart. {}', '{}個のダッシュボードが使っているため、消せません': 'In use by {} dashboards, so it cannot be deleted',
  '覚えることを書いてください': 'Write something to remember', '覚えられるのは{}件までです。使わないものを消してください': 'Memory holds up to {} items. Delete ones you do not need', 'メールアドレスを確かめてください': 'Check the email address', 'すでに登録されています': 'Already registered', 'この利用者は見つかりません': 'User not found', '最後の管理者は削除できません': 'The last admin cannot be deleted',
  '続けて失敗したため、止めています。15分ほど待ってから、もう一度お試しください': 'Too many failed attempts. Please wait about 15 minutes and try again',
  'この構成で作る': 'Build this plan', 'この構成で作る（選ばなかったもの: {}）': 'Build this plan (left out: {})', 'この構成はやめる': 'Cancel this plan', '作らずに取り消しました。': 'Cancelled. Nothing was built.', '1つ前の状態に戻しました。': 'Went back one step.', '質問の答えを追加: {}': 'Added an answer: {}', '追加しました': 'Added',
  '「{}」を集計できませんでした': 'Could not calculate “{}”', 'マート {} を作り直せませんでした。前の中身を使っています': 'Could not rebuild data mart {}. Using its previous contents',
  '追加の集計「{}」: {}': 'Breakdown “{}”: {}', '集計結果が0件です。条件が厳しすぎる可能性があります。': 'No results. The conditions may be too strict.', '結果が多いため、先頭の{}行だけを使っています。': 'Too many results, so only the first {} rows are used.', '条件ではキャンセルを除くとしていますが、SQLに注文の状態の条件がありません。': 'The conditions exclude cancelled orders, but the SQL does not filter on order status.',
  '結果の表にない数字が回答にあります: {}': 'The answer contains numbers that are not in the results: {}', '平均・割合・重複を除いた数を、足すか平均している可能性があります: {}': 'This may be adding up or averaging averages, ratios or distinct counts: {}', '在庫のように日をまたいで足せない数字を、足している可能性があります: {}': 'This may be adding up a number, such as stock, that must not be summed across days: {}',
  'AIのチェックが、内容の確認を勧めています。': 'The AI check suggests reviewing this.', 'AIのチェックを実行できませんでした。': 'The AI check could not be run.', '内訳の追加の集計を、最後まで実行できませんでした。': 'The breakdown could not be completed.',
  '結果が多く、途中で切れているため、グラフにせず表で示します。': 'Shown as a table because the results were cut off.', '比べる相手がないため、グラフにせず表で示します。': 'Shown as a table because there is nothing to compare.', 'この結果はグラフに向かないため、表で示します。': 'Shown as a table because this result does not suit a chart.', '違う切り口の数字が混ざっているため、グラフにせず表で示します。': 'Shown as a table because it mixes different breakdowns.',
  '比べる項目が{}個あり、線が重なって読めないため、表で示します。': 'Shown as a table because {} lines would overlap.', '続きのある並びではないため、折れ線でなく棒で示します。': 'Shown as bars because the items are not a continuous series.', '合計の行は、グラフには入れていません。': 'The total row is not in the chart.', 'グラフは表の先頭{}件です。': 'The chart shows the first {} rows.',
  '集計': 'Query', '追加の集計': 'Breakdown', '回答の文章': 'Written answer', '回答': 'Answer', '条件を了承': 'Conditions approved', '条件の修正依頼': 'Change requested', '条件を提示': 'Conditions proposed', 'SQLの誤りを直す': 'Fixing an SQL error', '回答できないと返答': 'Replied that it cannot answer', '追加の集計に失敗': 'Breakdown failed', 'プログラムのチェック': 'Program checks', 'AIのチェック': 'AI check', 'AIのチェックに失敗': 'AI check failed', '利用者の評価': 'User rating',
  // Claude Codeとの接続（MCP）
  'Claude Codeとの接続': 'Claude Code connections', 'Claude Codeとの接続 | AI分析': 'Claude Code connections | AI Analytics', 'Claude Codeからの接続を許可しますか？': 'Allow this Claude Code connection?',
  '許可すると、この接続元のClaudeが、あなたとして、あなたが見られるデータを集計できるようになります。質問と結果は記録され、管理者が見ます。': 'If you allow this, Claude there can query, as you, any data you can see. Questions and results are recorded and visible to admins.',
  '接続元が名乗っている名前': 'Name given by the client', '（名前なし）': '(no name)', '戻り先': 'Returns to', '{}（あなたのパソコン）': '{} (your computer)', '許可するあなた': 'Signed in as',
  'いま自分でClaude Codeからつなごうとしたのでなければ、許可しないでください。': 'If you did not just start this from Claude Code yourself, do not allow it.', '接続を許可する': 'Allow', '許可しない': 'Do not allow',
  'つなぎ方': 'How to connect', 'ターミナルで次を実行し、Claude Codeの中で /mcp を開いて ai-analytics を選ぶと、許可の画面が開きます。': 'Run this in a terminal, then open /mcp in Claude Code and choose ai-analytics. The permission page opens.',
  'つないでいるClaude Code': 'Connected', '{} に許可　最後に使った日時 {}': 'Allowed {}  Last used {}', '解除する': 'Disconnect', '本当に解除する': 'Really disconnect',
  '30日使わなければ、自動で切れます。': 'Connections end after 30 days without use.',
  // グループと見られるデータ
  'このグループには、{}つのうち{}つが見えません': '{0} panels, {1} hidden from this group', 'この人には、{}つのうち{}つが見えません': '{1} of {0} panels are hidden from this person',
  '確かめたので進める': 'Checked, go ahead', 'この人は{}さんの招待で登録しました。本人か確かめましたか': 'This person signed up through an invitation from {}. Have you checked who they are?',
  'この人が相手の本人か、確かめてください': 'Please check that this is really the person you mean', '一部が見えないことがあります': 'Some panels may be hidden from them', 'まだ登録していない人には届きません。登録のあとに、外して加え直してください': 'It does not reach people who have not signed up yet. After they sign up, remove and add them again',
  '{} さんの招待。管理者はまだ確認していません': 'Invited by {}. Not yet checked by an admin', '{} さんの招待。まだ確認していません': 'Invited by {}. Not checked yet', '本人と確かめた': 'I checked who this is', '{} さんの招待': 'Invited by {}', '本人と確認': 'Identity checked', '{}（もういない人）': '{} (no longer here)',
  '関係する表（全部を見られる人にだけ、この定義を見せます）': 'Related tables (only people who can see all of them see this definition)', '関係する表: {}': 'Related tables: {}', '関係する表が分かりません。選ぶまで管理者にだけ見せます': 'Related tables unknown. Shown to admins only until you choose', '{}に関係する表: {}': 'Table related to {}: {}',
  'まだ登録していない人には共有できません: {}': 'Not signed up yet, so you cannot share with: {}',
  'グループ': 'Groups', 'グループ | AI分析': 'Groups | AI Analytics', 'グループの名前': 'Group name', '見られる表': 'Tables this group can see', '見られる表: ': 'Tables: ',
  '責任者が招待できるメールのドメイン（空なら制限なし。複数はカンマで区切る）': 'Email domains group leads can invite (empty = no limit, separate with commas)', 'グループを削除': 'Deleted group', '保存しました。': 'Saved.', '加える人のメールアドレス': 'Email address to add',
  'まだ登録していない人なので、招待リンクを作りました。登録すると、このグループに入ります。': 'This person has not signed up yet, so an invite link was created. They join this group when they sign up.', '{} さんを加えました。': 'Added {}.', '責任者から外す': 'Remove as lead', '責任者にする': 'Make lead',
  '責任者なし': 'No lead', '責任者': 'Lead', '名前・見られる表を変える': 'Edit name and tables', 'なし（まだ何も見られません）': 'None (nothing visible yet)',
  '責任者が招待できるドメイン: ': 'Domains leads can invite: ', '本当に外す': 'Confirm remove', '新しいグループの名前': 'New group name', 'グループを作る': 'Create group',
  '入っているグループの表だけが見られます。どのグループにも入っていない人には、データを見せません。管理者はすべて見られます。': 'People see only the tables of their groups. People in no group see no data. Admins see everything.', 'このグループの人だけを、加えたり外したりできます。外すと、共有されたダッシュボードもすぐ見られなくなります。': 'You can add and remove people in this group only. People you remove lose access to its shared dashboards immediately.', '招待や変更の記録': 'Invite and change log', 'した人': 'By',
  'したこと': 'Action', '相手・内容': 'Person or details', 'グループと見られるデータ': 'Groups and data access', 'グループに入れる人は、下のグループで「加える」と、招待とまとめてできます。': 'To add someone to a group, use “Add” in the group below. It also creates the invite.',
  'あなたの権限では見られないデータを使っている部品です。': 'This panel uses data you do not have access to.', 'グループ「{}」': 'Group “{}”', 'グループに共有': 'Share with groups', '共有しても、相手のグループで見られない表を使う部品は、相手には見えません。': 'Panels that use tables a group cannot see stay hidden from that group.',
  'いまの権限では見られない部品があるため、中身は変えられません。共有と削除はできます。': 'Some panels use data you can no longer see, so you cannot edit this dashboard. You can still share or delete it.', 'ほかの人の会話{}件は、あなたに見られないデータの話を含むことがあるため、出していません。': '{} messages from other people are hidden because they may mention data you cannot see.', '見られるデータがまだありません。管理者に、グループへの追加を頼んでください': 'You do not have access to any data yet. Ask an admin to add you to a group', 'あなたが見られるデータだけでは答えられません。必要なデータがあれば、管理者に相談してください。': 'This cannot be answered with the data you can see. If you need more data, ask an admin.',
  'いまの権限では見られないデータを使っています': 'This uses data you no longer have access to', 'いまの権限では見られないデータを使っています。': 'This uses data you no longer have access to.', '一部のデータを更新できませんでした': 'Some data could not be updated', '見るだけの共有か、見られない部品があるため、変えられません': 'You cannot change this: it is view-only, or it has panels you cannot see',
  'いまの権限では見られない部品があるため、中身は変えられません': 'You cannot change this because it has panels you cannot see', '自分が入っていないグループには共有できません': 'You cannot share with a group you are not in', 'このグループの責任者か、管理者だけができます': 'Only this group’s lead or an admin can do this', '管理者だけが使えます': 'Admins only',
  'このグループは、もうありません': 'This group no longer exists', 'グループの名前を書いてください': 'Enter a group name', '同じ名前のグループがあります': 'A group with this name already exists', 'この表は、もうありません。画面を開き直してください': 'This table no longer exists. Please reload',
  'ドメインは example.co.jp の形で書いてください': 'Write domains like example.co.jp', 'すでにこのグループに入っています': 'Already in this group', 'このグループに入っていません': 'Not in this group', '責任者を外せるのは、管理者だけです': 'Only admins can remove a lead',
  'グループの責任者か、管理者だけが見られます': 'Only group leads and admins can view this', 'このグループに招待できるのは、{} のメールだけです': 'Only {} addresses can be invited to this group', 'この人には、ほかの人が出した招待があります。登録が済んでから追加するか、管理者に相談してください': 'Someone else has already invited this person. Add them after they sign up, or ask an admin', 'グループを作成': 'Created group',
  '設定を変更': 'Changed settings', '追加': 'Added', '外した': 'Removed', '責任者にした': 'Made lead',
  '責任者から外した': 'Removed as lead', '招待': 'Invited', '再設定リンクを作成': 'Created reset link', '招待した人が登録': 'Invitee signed up',
  '最初の管理者として登録': 'Registered as first admin', '利用者を削除': 'Deleted user',
  // ごみ箱とオーナー
  'マートとごみ箱': 'Marts & trash', 'マートとごみ箱 | AI分析': 'Marts & trash | AI Analytics', 'ごみ箱': 'Trash', '自分のマート': 'Your marts', '空です。': 'Empty.', '戻す': 'Restore', '種類': 'Type', 'オーナー': 'Owner', '消した人': 'Deleted by', '消した日時': 'Deleted at', '戻せる期限': 'Restorable until',
  '消したダッシュボードとマートです。期限までは戻せて、過ぎると自動で完全に消えます。ダッシュボードは、共有も元のまま戻ります。': 'Deleted dashboards and marts. You can restore them until the deadline; after that they are erased automatically. Dashboards come back with their sharing.',
  'よく使う集計を済ませた、共通の表です。使っているダッシュボードがなければ消せます。': 'Shared tables with common calculations done in advance. You can delete one when no dashboard uses it.', '{}個のダッシュボードが使っています': 'Used by {} dashboards',
  'オーナーを移す': 'Transfer ownership', '移す': 'Transfer', '新しいオーナーのメールアドレス': 'Email of the new owner', '移されました': 'Transferred', 'オーナー: {}': 'Owner: {}', '作った人: {}': 'Created by: {}',
  '消す、共有を変える、オーナーを移すことは、新しいオーナーだけができるようになります（管理者はいつでもできます）。': 'Only the new owner will be able to delete it, change sharing or transfer it (admins always can).',
  '{} に {} さんから、このダッシュボードのオーナーを移されました。': 'On {0}, {1} made you the owner of this dashboard.', '{} に {} さんから、このマートのオーナーを移されました。': 'On {0}, {1} made you the owner of this mart.', 'オーナーを移した': 'Transferred ownership', '「{}」を {} から {} へ': '“{0}” from {1} to {2}',
  '{}人': '{} people', '{}個のグループ': '{} groups', '{}人、{}個のグループ': '{0} people, {1} groups', '、ログインできる全員': ', everyone who can sign in', 'いま{}に共有しています。消すと、その人たちからも見えなくなります。': 'Shared with {}. They will lose access too. ', 'だれにも共有していません。': 'Not shared with anyone. ',
  '30日間は「マートとごみ箱」から戻せます。': 'You can restore it from “Marts & trash” for 30 days.', 'ごみ箱に入れる': 'Move to trash', '本当に入れる（30日間は戻せます）': 'Really move it (restorable for 30 days)', 'ごみ箱の中の{}個を含めて、使われている間は消せません。': 'Cannot be deleted while in use (including {} in the trash).',
  'ほかの人が足した部品は外せません。': 'You cannot remove panels added by others.', 'ほかの人が足した部品は外せません。外せるのは、足した人、オーナー、管理者です': 'You cannot remove panels added by others. Only the person who added it, the owner or an admin can',
  '1つ前の状態に戻しました。ほかの人が足した部品は残しました。': 'Restored the previous state. Panels added by others were kept.', 'オーナーだけができます': 'Only the owner can do this', '先にほかの人が変えました。画面を開き直してください': 'Someone else changed it first. Reload the page',
  '{}個のダッシュボードが使っているため、消せません（うち{}個はごみ箱の中）': '{0} dashboards use it ({1} in the trash), so it cannot be deleted', '同じ名前のマートが、先に作られています。それを消してから戻してください': 'A mart with the same name already exists. Delete it first, then restore', '元の表が変わったか、読めなくなったため、作り直せませんでした': 'Could not rebuild it: a source table changed or is no longer readable',
  'まだ登録していない人には移せません': 'This person has not signed up yet', '移せるのは、同じグループの人だけです。ほかの人に移すときは、管理者に頼んでください': 'You can transfer only to people in your groups. Ask an admin for anyone else', 'この人は、すでにオーナーです': 'This person is already the owner', 'この人は元の表を全部は見られないため、このマートを移せません': 'This person cannot see all the source tables, so the mart cannot be transferred',
  '接続をやり直してください': 'Please connect again', '接続をやり直してください | AI分析': 'Please connect again | AI Analytics', 'このClaude Codeの登録は、期限が切れて消えています。許可しないまま1時間たつか、30日使わないと消えます。': 'The registration of this Claude Code has expired. It is removed after 1 hour without approval, or 30 days without use.',
  'ターミナルで次の2つを順に実行してください。': 'Run these two commands in a terminal, in order.', 'そのあとClaude Codeの中で /mcp を開いて ai-analytics を選ぶと、許可の画面が開きます。別の名前で登録したときは、ai-analytics をその名前に変えてください。': 'Then open /mcp in Claude Code and choose ai-analytics to get the approval page. If you used another name, replace ai-analytics with it.',
  '元に戻すと、ほかの人が足した部品と合わせて{}個を超えるため、何も変えていません。いらない部品を外してから、もう一度お試しください': 'Nothing was changed: undoing would exceed {} panels together with those added by others. Remove some panels and try again',
};
const LANG = localStorage.getItem('lang') === 'en' ? 'en' : 'ja';
const fill = (text, values) => { let next = 0; return text.replace(/\{(\d?)\}/g, (_, n) => values[n === '' ? next++ : +n]); };
// 画面の中の文。L`選んだ${n}つを作る` のように書く
function L(parts, ...values) {
  const key = parts.join('{}');
  return fill(LANG === 'en' ? EN[key] ?? key : key, values);
}
// サーバーから届いた文。決まった文なら訳し、それ以外はそのまま返す
let patterns = null;
function tr(text) {
  if (LANG !== 'en' || !text) return text;
  if (text in EN) return EN[text];
  patterns ??= Object.keys(EN).filter(k => /[^{}（）　「」:\s]{4}/.test(k.replaceAll('{}', '')) && k.includes('{}'))
    .map(k => [new RegExp('^' + k.split('{}').map(p => p.replace(/[.*+?^$()|[\]\\]/g, '\\$&')).join('([\\s\\S]+?)') + '$'), EN[k]]);
  for (const [pattern, to] of patterns) { const found = pattern.exec(text); if (found) return fill(to, found.slice(1).map(tr)); }
  return text;
}
document.documentElement.lang = LANG;
if (LANG === 'en') {  // 最初からHTMLに書いてある文を置き換える
  document.title = tr(document.title);
  const walk = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  while (walk.nextNode()) { const node = walk.currentNode, text = node.data.trim(); if (!node.parentElement.closest('script') && text in EN) node.data = node.data.replace(text, () => EN[text]); }
  document.querySelectorAll('[placeholder], [aria-label]').forEach(x => ['placeholder', 'aria-label'].forEach(a => { if (x.hasAttribute(a)) x.setAttribute(a, tr(x.getAttribute(a))); }));
}
document.querySelector('header').append(Object.assign(document.createElement('button'), {type: 'button', className: 'link lang', lang: LANG === 'en' ? 'ja' : 'en', textContent: LANG === 'en' ? '日本語' : 'English',
  onclick: () => { localStorage.setItem('lang', LANG === 'en' ? 'ja' : 'en'); location.reload(); }}));
