// 質問の答えのグラフ。形はサーバーの charts.py が決め、値は結果の表と同じものを使う。
const cssColor = name => getComputedStyle(document.documentElement).getPropertyValue(name).trim();
const HUES = ['#257de0', '#f47230', '#00b894', '#f2a600', '#ee7fac', '#008a17'];  // 隣り合う色の見分けやすさを検証済み
const shorten = v => Math.abs(v) >= 1e8 ? (v / 1e8).toLocaleString('ja-JP', {maximumFractionDigits: 1}) + L`億`
  : Math.abs(v) >= 1e4 ? (v / 1e4).toLocaleString('ja-JP', {maximumFractionDigits: Math.abs(v) >= 1e6 ? 0 : 1}) + L`万`
  : v.toLocaleString('ja-JP', {maximumFractionDigits: 2});
const inLabel = v => Math.abs(v) < 1e5 ? v.toLocaleString('ja-JP', {maximumFractionDigits: 2}) : shorten(v);  // 1万台を「1万」に丸めない
const full = (v, unit) => v === null || v === undefined ? L`データなし` : v.toLocaleString('ja-JP', {maximumFractionDigits: 2}) + unit;

function hues(series) {
  if (series.length === 1) return [cssColor('--main')];
  // 前と今の比較は、前を灰色にして今を目立たせる
  if (series.length === 2 && series.every(s => /\d+月|\d+年|前月|前年|今月|今年|当月/.test(s.name))) return ['#a3afba', cssColor('--main')];
  return HUES;
}
function plot(kind, labels, data, tall = 0) {
  const {unit, series} = data, many = series.length > 1, bar = kind === 'bar', line = kind === 'line';
  const values = series.flatMap(s => s.values).filter(v => v !== null), high = Math.max(...values), low = Math.min(...values);
  const pad = (high - low || Math.abs(high) || 1) * .25, base = line && low > high * .4 ? Math.max(0, low - pad) : null;
  const span = Math.max(high, 0) - Math.min(low, 0) || 1, signed = !line && !many && low < 0 && high > 0;
  // 線の右端に名前を置くのは、互いに重ならないときだけ。重なるなら上の凡例に任せる
  const ends = series.map(s => s.values.at(-1)).sort((a, b) => a - b), reach = high - (base ?? Math.min(low, 0)) || 1;
  const named = line && many && !ends.includes(null) && ends.every((v, i) => !i || v - ends[i - 1] > reach * .1);
  const ink = cssColor('--ink'), sub = cssColor('--sub'), rule = cssColor('--line'), palette = hues(series);
  const roomy = bar ? labels.length * (many ? series.length * 17 + 14 : 34) + 20 + (many ? 34 : 0) : 280;
  const height = tall ? Math.max(tall, bar ? roomy * .7 : 140) : roomy;  // 棒は、名前と数字が重なるほどには縮めない
  const box = el('div', {style: `height:${height}px`, role: 'img', ariaLabel: L`${data.title}のグラフ。同じ数字が下の表にあります`});
  const option = width => {  // 数字の置き場所は、画面の幅に合わせて決める
    const room = 84, sides = (high > 0) + (low < 0), extra = span * room / Math.max(width - 110 - room * sides, 60);
    const slot = (width - 70) / (labels.length * series.length);
    const names = {type: 'category', data: labels, inverse: bar, axisTick: {show: false}, axisLine: {lineStyle: {color: rule}},
      axisLabel: {color: bar ? ink : sub, fontSize: 13, ...(bar ? {width: 120, overflow: 'truncate', interval: 0} : {hideOverlap: true})}};
    const scale = {type: 'value', splitNumber: 3, axisLabel: {show: !bar, color: sub, fontSize: 13, formatter: shorten, showMinLabel: !base, showMaxLabel: base === null},
      splitLine: {show: !bar, showMinLine: false, showMaxLine: base === null, lineStyle: {color: rule}}, ...(base === null ? {} : {min: base, max: high + pad}),
      ...(bar ? {max: high > 0 ? high + extra : 0, min: low < 0 ? low - extra : 0} : {})};
    const show = (s, i) => {  // 線は最後・最高・最低、狭い画面の縦棒は最後と最高だけに数字を出す
      if (bar) return labels.length * series.length <= 40;
      if (!line && slot >= 50) return true;
      const real = s.values.filter(v => v !== null);
      return !many && (i === s.values.findLastIndex(v => v !== null) || s.values[i] === Math.max(...real) || (line && s.values[i] === Math.min(...real)));
    };
    return {
      animation: false, color: palette, textStyle: {fontFamily: getComputedStyle(document.body).fontFamily},
      grid: {left: 4, right: named ? 84 : bar ? 12 : 24, top: many ? 38 : line ? 26 : bar ? 4 : 24, bottom: 4, containLabel: true},
      legend: many ? {top: 0, left: 0, itemWidth: 14, itemHeight: 10, textStyle: {color: ink, fontSize: 13}, icon: 'roundRect'} : {show: false},
      xAxis: bar ? scale : names, yAxis: bar ? names : scale,
      tooltip: {trigger: 'axis', confine: true, axisPointer: line ? {type: 'line', lineStyle: {color: sub, type: 'solid'}} : {type: 'shadow'},
        formatter: p => el('div', {className: 'tip'}, el('div', {textContent: labels[p[0].dataIndex]}),
          ...p.map(x => el('div', {}, many ? el('i', {style: `background:${x.color}`}) : null, many ? x.seriesName + ' ' : null, el('strong', {textContent: full(series[x.seriesIndex].values[x.dataIndex], unit)}))))},
      series: series.map((s, n) => ({
        name: s.name, type: line ? 'line' : 'bar', barMaxWidth: many ? 16 : bar ? 18 : 44, barGap: '12%',
        data: s.values.map((v, i) => ({value: v, label: {show: v !== null && show(s, i), position: line
          ? ((s.values[i - 1] ?? Infinity) > v && (s.values[i + 1] ?? Infinity) > v ? 'bottom' : 'top') : bar ? (v < 0 ? 'left' : 'right') : (v < 0 ? 'bottom' : 'top')},
          itemStyle: line ? undefined : {...(signed ? {color: cssColor(v < 0 ? '--down' : '--up')} : {}), borderRadius: bar ? (v < 0 ? [4, 0, 0, 4] : [0, 4, 4, 0]) : (v < 0 ? [0, 0, 4, 4] : [4, 4, 0, 0])}})),
        symbol: 'circle', showAllSymbol: labels.length <= 40, showSymbol: labels.length <= 40, symbolSize: 8, lineStyle: {width: 2.5},
        label: {color: ink, fontSize: 13, formatter: p => inLabel(p.value) + unit},
        endLabel: {show: named, formatter: '{a}', color: ink, fontSize: 13, width: 76, overflow: 'truncate'},
        labelLayout: line ? {hideOverlap: false, moveOverlap: 'shiftY'} : {hideOverlap: true},
      })),
    };
  };
  let chart = null;
  const watch = new ResizeObserver(() => {
    if (!box.isConnected) { chart?.dispose(); chart = null; watch.disconnect(); return; }
    if (!box.clientWidth) return;
    if (chart) chart.resize();
    else chart = echarts.init(box, null, {renderer: 'svg'});
    chart.setOption(option(box.clientWidth));
  });
  watch.observe(box);
  return el('figure', {}, el('figcaption', {}, el('b', {textContent: data.title + (unit ? L`（${unit}）` : '')}),
    base ? el('span', {className: 'sub', textContent: L` 変化を見やすくするため、縦軸は0から始めていません`}) : null), box);
}
// --- 持ち出し。表はCSV、グラフは画像にする
function csv(result) {
  const cell = v => {
    let text = v === null || v === undefined ? '' : String(v);
    if (typeof v === 'string' && /^[=+\-@\t\r]/.test(text)) text = "'" + text;  // 表計算ソフトに、文字を式として実行させない
    return /[",\r\n]/.test(text) ? `"${text.replaceAll('"', '""')}"` : text;
  };
  return new Blob(['\ufeff' + [result.columns, ...result.rows].map(r => r.map(cell).join(',') + '\r\n').join('')], {type: 'text/csv'});  // 先頭の印は、Excelの文字化けを防ぐ
}
// 題名と注意書きも一緒に描く。貼り付けた先で、何の数字か分かるようにする
async function picture(title, figures) {
  const parts = await Promise.all([...figures].map(async f => {
    const svg = f.querySelector('svg'), {width, height} = svg.getBoundingClientRect(), copy = svg.cloneNode(true), image = new Image();
    copy.setAttribute('xmlns', 'http://www.w3.org/2000/svg'); copy.setAttribute('width', width); copy.setAttribute('height', height);
    image.src = 'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(new XMLSerializer().serializeToString(copy));
    await image.decode();
    return {image, width, height, name: f.querySelector('b').textContent, note: f.querySelector('.sub')?.textContent.trim() ?? ''};
  }));
  const canvas = document.createElement('canvas'), pen = canvas.getContext('2d'), pad = 24, font = getComputedStyle(document.body).fontFamily;
  const width = Math.max(480, ...parts.map(p => p.width)), lines = [''];
  pen.font = `600 18px ${font}`;
  for (const c of title) { if (pen.measureText(lines.at(-1) + c).width > width) lines.push(''); lines[lines.length - 1] += c; }
  const height = lines.length * 26 + 10 + parts.reduce((sum, p) => sum + p.height + (p.note ? 68 : 48), 0);
  canvas.width = (width + pad * 2) * 2; canvas.height = (height + pad * 2) * 2;
  pen.scale(2, 2); pen.fillStyle = '#fff'; pen.fillRect(0, 0, width + pad * 2, height + pad * 2); pen.textBaseline = 'top';
  let y = pad;
  const write = (text, style, color, step) => { pen.font = `${style} ${font}`; pen.fillStyle = cssColor(color); pen.fillText(text, pad, y, width); y += step; };
  lines.forEach(line => write(line, '600 18px', '--ink', 26));
  y += 10;
  for (const p of parts) {
    write(p.name, '600 14px', '--ink', 24);
    if (p.note) write(p.note, '13px', '--sub', 20);
    pen.drawImage(p.image, pad, y, p.width, p.height); y += p.height + 24;
  }
  return new Promise((done, fail) => canvas.toBlob(b => b ? done(b) : fail(new Error(L`画像にできませんでした`)), 'image/png'));
}
// 名前と場所を選んで保存する。選ぶ画面がないブラウザでは、ダウンロードにする
async function saveAs(name, extension, type, make) {
  const file = name.replace(/[\\/:*?"<>|\s]+/g, '_').slice(0, 60) + extension;
  if (window.showSaveFilePicker) {
    const place = await showSaveFilePicker({suggestedName: file, types: [{accept: {[type]: [extension]}}]}), out = await place.createWritable();
    await out.write(await make()); await out.close();
    return L`保存しました`;
  }
  const link = el('a', {href: URL.createObjectURL(await make()), download: file});
  link.click(); setTimeout(() => URL.revokeObjectURL(link.href), 60000);
  return L`ダウンロードしました`;
}
function takeOut(title, result, figures) {
  const note = el('span', {className: 'sub', ariaLive: 'polite'});
  const button = (text, act) => el('button', {type: 'button', className: 'link', textContent: text, onclick: async () => {
    note.textContent = '';
    try { note.textContent = await act(); } catch (e) { if (e.name !== 'AbortError') note.textContent = L`できませんでした。` + (e.name === 'NotAllowedError' ? L`ブラウザの許可を確かめてください` : e.message); }
  }});
  return el('div', {className: 'takeout'}, ...(figures().length ? [
    button(L`画像をコピー`, async () => { await navigator.clipboard.write([new ClipboardItem({'image/png': picture(title, figures())})]); return L`コピーしました`; }),
    button(L`画像を保存`, () => saveAs(title, '.png', 'image/png', () => picture(title, figures())))] : []),
    button(result.truncated ? L`CSVを保存（先頭${result.rows.length}行だけ）` : L`CSVを保存`, () => saveAs(title, '.csv', 'text/csv', async () => csv(result))), note);
}
// グラフと、もとの数字の表をまとめて返す。fold は、グラフがあるときに表を畳む行数
function resultView(chat, fold = 6, tall = 0) {
  const c = chat.chart, rows = table(chat.result), long = c?.kind && chat.result.rows.length > fold;
  const plots = c?.kind ? el('div', {className: 'plots'}, ...c.charts.map(data => plot(c.kind, c.labels, data, tall && Math.round(tall / c.charts.length)))) : null;
  if (tall && !plots) rows.style.maxHeight = tall + 'px';
  return el('div', {}, plots,
    c?.note ? el('p', {className: 'sub', textContent: tr(c.note)}) : null,
    long ? el('details', {}, el('summary', {textContent: L`表で見る（${chat.result.rows.length}行）`}), rows) : rows,
    takeOut(chat.title ?? chat.question ?? L`集計結果`, chat.result, () => plots?.querySelectorAll('figure') ?? []));
}
// 答えのために追加で調べた集計
function extrasView(chat) {
  if (!chat.extras?.length) return null;
  return el('section', {className: 'extras'}, el('h3', {textContent: L`根拠にした内訳`}), el('p', {className: 'sub', textContent: L`同じ定義で、AIが切り口を選んで集計しました。`}),
    el('div', {className: 'grid'}, ...chat.extras.map(e => el('section', {className: 'card' + (e.chart?.kind ? '' : ' wide')}, el('h4', {textContent: e.title}), resultView(e, 0), sqlBox(e.sql)))));
}
