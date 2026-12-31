// グループの管理。管理者は管理画面で全部のグループを、責任者は「グループ」の画面で自分のグループだけを扱う
const linkBox = (who, link) => {
  const box = el('input', {readOnly: true, value: `${location.origin}/join#${link.token}`, ariaLabel: L`リンク`});
  return el('div', {className: 'made'}, el('div', {className: 'row'}, box, el('button', {type: 'button', textContent: L`コピー`,
      onclick: e => { box.select(); navigator.clipboard.writeText(box.value).then(() => { e.target.textContent = L`コピーしました`; }, () => {}); }})),
    el('p', {className: 'sub', textContent: L`${who} さんだけに渡してください。${clock(link.expires_at)}まで、1回だけ使えます。この画面を閉じると、もう表示できません。`}));
};
function groupPanel(place) {
  let state = null, opened = '', note = null;  // opened は設定を開いているグループ。note は [グループのID, 出すもの]
  const send = async (id, path, body, after) => {
    try { state = await api('/api/groups' + path, body); note = after ? [id, after(state)] : null; }
    catch (e) { note = [id, e.ask ? askBox(e.ask, () => send(id, path, {...body, sure: true}, after)) : el('div', {className: 'warn', role: 'alert', textContent: e.message})]; }
    draw();
  };
  const noteFor = id => el('div', {ariaLive: 'polite'}, note?.[0] === id ? note[1] : null);

  function settings(g) {
    const name = el('input', {value: g.name, maxLength: 40, required: true}), mine = new Set(g.tables.map(t => t.name));
    const checks = state.tables.map(t => el('input', {type: 'checkbox', checked: mine.has(t.name), value: t.name}));
    const domains = el('input', {value: g.domains.join(', '), maxLength: 500, placeholder: 'example.co.jp'});
    const form = el('form', {className: 'stack'}, el('label', {}, L`グループの名前`, name),
      el('fieldset', {}, el('legend', {textContent: L`見られる表`}), ...state.tables.map((t, i) => el('label', {className: 'check'}, checks[i], el('span', {textContent: t.title}), t.title === t.name ? null : el('code', {textContent: t.name})))),
      el('label', {}, L`責任者が招待できるメールのドメイン（空なら制限なし。複数はカンマで区切る）`, domains),
      el('div', {className: 'row'}, el('button', {className: 'main', textContent: L`保存`}), el('button', {type: 'button', textContent: L`やめる`, onclick: () => { opened = ''; note = null; draw(); }}),
        sure(L`グループを削除`, L`本当に削除する`, () => { opened = ''; send('', `/${g.id}/delete`, {}); })));
    form.onsubmit = e => { e.preventDefault(); send(g.id, '/' + g.id, {name: name.value, tables: checks.filter(c => c.checked).map(c => c.value), domains: domains.value.split(/[,、\s]+/).filter(Boolean)},
      () => { opened = ''; return el('p', {className: 'sub', textContent: L`保存しました。`}); }); };
    return form;
  }
  function card(g) {
    const mail = el('input', {type: 'email', maxLength: 254, required: true, placeholder: L`加える人のメールアドレス`, ariaLabel: L`加える人のメールアドレス`});
    const form = el('form', {className: 'invite'}, mail, el('button', {textContent: L`加える`}));
    form.onsubmit = e => { e.preventDefault(); const who = mail.value.trim().toLowerCase();
      send(g.id, `/${g.id}/add`, {email: who}, s => s.link ? el('div', {}, el('b', {textContent: L`まだ登録していない人なので、招待リンクを作りました。登録すると、このグループに入ります。`}), linkBox(who, s.link)) : el('p', {className: 'sub', textContent: L`${who} さんを加えました。`})); };
    const lead = m => el('button', {type: 'button', className: 'link', textContent: m.lead ? L`責任者から外す` : L`責任者にする`, onclick: () => send(g.id, `/${g.id}/lead`, {email: m.email, lead: !m.lead})});
    return el('section', {className: 'card team'}, el('div', {className: 'row'}, el('h3', {textContent: g.name}), g.members.some(m => m.lead) ? null : el('span', {className: 'guess', textContent: L`責任者なし`}),
        state.admin && opened !== g.id ? el('button', {type: 'button', className: 'link', textContent: L`名前・見られる表を変える`, onclick: () => { opened = g.id; note = null; draw(); }}) : null),
      opened === g.id ? settings(g) : el('p', {}, el('span', {className: 'sub', textContent: L`見られる表: `}), g.tables.map(t => t.title).join(L`、`) || L`なし（まだ何も見られません）`),
      opened !== g.id && g.domains.length ? el('p', {className: 'sub', textContent: L`責任者が招待できるドメイン: ` + g.domains.join(L`、`)}) : null,
      el('ul', {className: 'members'}, ...g.members.map(m => el('li', {}, el('span', {textContent: m.email}), m.lead ? el('span', {className: 'tag', textContent: L`責任者`}) : null,
        m.unchecked ? el('span', {className: 'guess', textContent: L`${m.unchecked} さんの招待。管理者はまだ確認していません`}) : null,
        state.admin ? lead(m) : null, state.admin || !m.lead ? sure(L`外す`, L`本当に外す`, () => send(g.id, `/${g.id}/drop`, {email: m.email})) : null))),
      form, noteFor(g.id));
  }
  function draw() {
    const name = el('input', {maxLength: 40, required: true, placeholder: L`新しいグループの名前`, ariaLabel: L`新しいグループの名前`}), make = el('form', {className: 'invite'}, name, el('button', {className: 'main', textContent: L`グループを作る`}));
    make.onsubmit = e => { e.preventDefault(); const title = name.value.trim(), before = new Set(state.groups.map(g => g.id));
      send('', '', {name: title}, s => { opened = s.groups.find(g => !before.has(g.id))?.id ?? ''; return ''; }); };
    place.replaceChildren(el('p', {className: 'sub', textContent: state.admin ? L`入っているグループの表だけが見られます。どのグループにも入っていない人には、データを見せません。管理者はすべて見られます。`
        : L`このグループの人だけを、加えたり外したりできます。外すと、共有されたダッシュボードもすぐ見られなくなります。`}),
      state.admin ? make : '', noteFor(''), ...state.groups.map(card),
      state.log.length ? el('details', {className: 'card'}, el('summary', {textContent: L`招待や変更の記録`}), el('div', {className: 'scroll'}, el('table', {}, el('thead', {}, el('tr', {}, ...[L`時刻`, L`した人`, L`したこと`, L`相手・内容`, L`グループ`].map(h => el('th', {textContent: h})))),
        el('tbody', {}, ...state.log.map(e => el('tr', {}, ...[clock(e.at), e.by, tr(e.what), e.who, e.name].map(t => el('td', {textContent: t})))))))) : '');
  }
  const load = () => api('/api/groups').then(found => { state = found; draw(); }).catch(e => place.replaceChildren(el('div', {className: 'warn', textContent: e.message})));
  load();
  return load;  // 利用者を消したあとなどに読み直す
}
