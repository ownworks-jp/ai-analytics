// 文字はすべて textContent で入れる。質問文やAIの返答をHTMLとして解釈しない。
function el(tag, props = {}, ...children) {
  const node = Object.assign(document.createElement(tag), props);
  node.append(...children.filter(c => c !== null && c !== undefined));
  return node;
}
async function api(path, body) {
  const response = await fetch(path, body === undefined ? {} : {
    method: 'POST', body: JSON.stringify(body),
    headers: {'Content-Type': 'application/json', 'X-Requested-With': 'ai-analytics-demo'},
  });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw Object.assign(new Error(typeof data.detail === 'string' ? tr(data.detail) : L`処理できませんでした`), {ask: data.detail?.ask});
  return data;
}
// サーバーが進める前に確かめるよう求めたとき。確かめたら、同じ操作をもう一度送る
const askBox = (asks, run) => el('div', {className: 'warn', role: 'alert'}, list(asks.map(tr)), el('button', {type: 'button', textContent: L`確かめたので進める`, onclick: run}));
const list = items => el('ul', {}, ...items.map(text => el('li', {textContent: text})));
function table(result) {
  const cell = v => typeof v === 'number'
    ? el('td', {className: 'num', textContent: v.toLocaleString('ja-JP')})
    : el('td', {textContent: v ?? L`（なし）`});
  return el('div', {className: 'scroll'}, el('table', {},
    el('thead', {}, el('tr', {}, ...result.columns.map((c, i) => el('th', {textContent: c, className: typeof result.rows[0]?.[i] === 'number' ? 'num' : ''})))),
    el('tbody', {}, ...result.rows.map(r => el('tr', {}, ...r.map(cell))))));
}
// 消す・外す操作は、同じボタンを2回押したときだけ動かす
function sure(text, again, run) {
  const button = el('button', {type: 'button', className: 'link', textContent: text});
  button.onclick = () => { if (button.dataset.sure) run(); else { button.dataset.sure = 1; button.textContent = again; } };
  return button;
}
const clock = s => new Date(s).toLocaleString(LANG === 'en' ? 'en-US' : 'ja-JP', {hourCycle: 'h23', month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit'});
// AIが仮に決めた条件と、メモリから決めた条件は、見落とさないよう印を付ける
const conditionList = conditions => el('ul', {className: 'conditions'}, ...conditions.map(c => el('li', {}, c.replace(/[（(](仮|メモリ)[）)]/g, ''),
  ...[...c.matchAll(/[（(](仮|メモリ)[）)]/g)].map(m => el('span', {className: 'guess', textContent: tr(m[1])})))));
function learnedNote(items) {
  if (!items?.length) return null;
  const box = el('div', {className: 'learned'}, el('b', {textContent: L`メモリに入れました`}), ...items.map(m => el('div', {}, m.text + ' ', el('button', {type: 'button', className: 'link', textContent: L`取り消す`,
    onclick: e => api(`/api/memory/${m.id}/delete`, {}).then(() => { e.target.parentNode.remove(); if (box.children.length < 2) box.remove(); }).catch(() => {})}))));
  return box;
}
// 使うモデル。最後に選んだものを、このブラウザで覚える
function modelPicker(me) {
  const pick = el('select', {ariaLabel: L`使うAIモデル`, hidden: me.models.length < 2}, ...me.models.map(m => el('option', {value: m.id, textContent: m.name})));
  const last = localStorage.getItem('model');
  if (me.models.some(m => m.id === last)) pick.value = last;
  pick.onchange = () => localStorage.setItem('model', pick.value);
  return pick;
}
const sqlBox = sql => el('details', {}, el('summary', {textContent: L`実行したSQL`}), el('pre', {textContent: sql}));
const warnBox = issues => el('div', {className: 'warn'}, el('b', {textContent: L`確認してください`}), list(issues.map(tr)));

// ログインと登録の画面で使う。成功したら、サーバーが返した行き先へ移る
function problem(text) {
  const box = document.querySelector('#problem');
  box.hidden = false; box.textContent = text;
}
async function submit(button, path, body) {
  button.disabled = true;
  try { const done = await api(path, body()); location.href = done.url || done.next; }
  catch (e) { problem(e.message); button.disabled = false; }
}
function ssoButtons(box, body, ready = () => true) {
  if (!isSecureContext) problem(L`https で開いてください。このままではログインできません。`);
  api('/api/auth/providers').then(found => box.append(...found.map(p => el('button', {type: 'button', textContent: L`${p.name}でログイン`,
    onclick: e => { if (ready()) submit(e.target, '/api/auth/sso/' + p.id, body); }})))).catch(e => problem(e.message));
}

// どの画面にも同じリンクを出す。管理画面は管理者にだけ見せる
const account = document.body.hasAttribute('data-guest') ? null : api('/api/me');
// オーナーを移す。候補から選ぶか、メールを書く。確かめることがあれば、答えてから移す
function ownerForm(path, done) {
  const names = el('datalist', {id: 'heirs'}), mail = el('input', {type: 'email', maxLength: 254, required: true, placeholder: L`新しいオーナーのメールアドレス`, ariaLabel: L`新しいオーナーのメールアドレス`});
  const note = el('div', {ariaLive: 'polite'}), form = el('form', {className: 'invite'}, mail, names, el('button', {textContent: L`移す`}));
  mail.setAttribute('list', 'heirs');
  api(path + '/heirs').then(found => names.append(...found.map(value => el('option', {value})))).catch(() => {});
  const send = sure => api(path + '/transfer', {email: mail.value.trim(), sure}).then(done)
    .catch(e => note.replaceChildren(e.ask ? askBox(e.ask, () => send(true)) : el('div', {className: 'warn', role: 'alert', textContent: e.message})));
  form.onsubmit = e => { e.preventDefault(); send(false); };
  mail.oninput = () => note.replaceChildren();
  return el('section', {className: 'card owner'}, el('h3', {textContent: L`オーナーを移す`}), form, note,
    el('p', {className: 'sub', textContent: L`消す、共有を変える、オーナーを移すことは、新しいオーナーだけができるようになります（管理者はいつでもできます）。`}));
}
function links(admin, lead, mcp, handed) {
  const pages = [['/', L`質問`], ['/data', L`データソース`], ['/memory', L`メモリ`], ...(mcp ? [['/connect', L`Claude Codeとの接続`]] : []), ['/trash', L`マートとごみ箱`], ...(lead ? [['/group', L`グループ`]] : []), ...(admin ? [['/admin', L`管理`]] : [])];
  return el('nav', {ariaLabel: L`画面の切り替え`}, ...pages.map(([href, textContent]) =>
    el('a', {href, textContent, ariaCurrent: location.pathname === href ? 'page' : null}, href === '/trash' && handed ? el('small', {textContent: L`移されました`}) : null)));
}
if (account) {
  const header = document.querySelector('header');
  header.querySelector('h1').after(links(false));
  const boards = el('nav', {id: 'boards', ariaLabel: L`ダッシュボード`}, el('h2', {textContent: L`ダッシュボード`}));
  header.querySelector('nav').after(boards);
  api('/api/boards').then(found => boards.append(...found.map(b => el('a', {href: '/board/' + b.id, ariaCurrent: location.pathname === '/board/' + b.id ? 'page' : null},
    b.title, b.handed ? el('small', {textContent: L`移されました`}) : b.role === 'owner' ? null : el('small', {textContent: L`共有`}), b.notice ? el('small', {className: 'soon', textContent: L`停止予告`}) : null)), el('a', {href: '/board', textContent: L`＋ 新しく作る`, ariaCurrent: location.pathname === '/board' ? 'page' : null}))).catch(() => {});
  account.then(me => {
    header.querySelector('nav').replaceWith(links(me.admin, me.lead, me.mcp, me.handed));
    if (me.login) header.append(el('div', {className: 'who sub'}, me.user, el('button', {type: 'button', className: 'link', textContent: L`ログアウト`,
      onclick: () => api('/api/auth/logout', {}).then(() => { location.href = '/login'; }).catch(e => alert(e.message))})));
  }).catch(() => {});
}
