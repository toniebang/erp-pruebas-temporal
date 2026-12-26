// Numera capítulos y temas, y crea aperturas, índice, referencias y encabezados de página.
(() => {
  const pages = window.__pages || {};
  const pg = (id) => (pages[id] ? String(pages[id]) : '00');
  const ROLES = { A: 'Administrador', C: 'Contador', R: 'Recursos Humanos', V: 'Consulta' };
  const chapters = [...document.querySelectorAll('.chapter')];
  const label = {};
  let css = '';
  let toc = '';
  const slug = (s) => s.normalize('NFD').replace(/[̀-ͯ]/g, '').toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '');

  chapters.forEach((chapter, index) => {
    const mark = chapter.dataset.mark || String(index + 1);
    const { title, lead } = chapter.dataset;
    label[chapter.id] = chapter.dataset.mark ? title : `Capítulo ${mark}`;
    chapter.style.page = `c${index}`;
    css += `@page c${index} {
      @top-left { content: "${title}"; font: 500 8pt Inter; color: #606d65; padding-top: 3mm; }
      @bottom-left { content: "OhadaERP · Manual del piloto · v1"; font: 400 8pt Inter; color: #606d65; }
      @bottom-right { content: counter(page); font: 600 9.5pt Inter; color: #15553f; }
    }
    `;
    const topics = [...chapter.querySelectorAll('h2')].map((h2, i) => {
      const text = h2.textContent.trim();
      const num = `${mark}.${i + 1}`;
      h2.id ||= `${chapter.id}-${slug(text)}`;
      label[h2.id] = num;
      h2.innerHTML = `<span class="num">${num}</span><span>${h2.innerHTML}</span>`;
      return { id: h2.id, text, num };
    });
    const mini = topics.map((t) => `<a href="#${t.id}"><i>${t.num}</i>${t.text}<b>${pg(t.id)}</b></a>`).join('');
    chapter.insertAdjacentHTML('afterbegin', `<header class="opener"><div class="n">${mark}</div><h1>${title}</h1><div class="dbl"></div><p class="lead">${lead}</p><nav class="mini">${mini}</nav></header>`);
    toc += `<div class="g"><a href="#${chapter.id}"><i>${mark}</i>${title}<b>${pg(chapter.id)}</b></a>${topics
      .map((t) => `<a class="t" href="#${t.id}"><i>${t.num}</i>${t.text}<b>${pg(t.id)}</b></a>`).join('')}</div>`;
  });

  document.querySelector('#indice').innerHTML = toc;
  document.querySelectorAll('.who').forEach((node) => {
    const roles = node.dataset.r.split(' ');
    node.innerHTML = `Lo puede hacer: ${roles.map((r) => `<span>${ROLES[r]}</span>`).join('')}${node.innerHTML ? `<em style="font-style:normal">${node.innerHTML}</em>` : ''}`;
  });
  // <a data-ref="id"> → «5.2, pág. 21»
  document.querySelectorAll('a[data-ref]').forEach((node) => {
    const id = node.dataset.ref;
    if (!document.getElementById(id)) throw new Error(`Referencia sin destino: ${id}`);
    node.href = `#${id}`;
    const text = /^\d/.test(label[id] || '') ? `apartado ${label[id]}` : (label[id] || '').replace('Capítulo', 'capítulo');
    node.textContent = `${text}, pág. ${pg(id)}`;
  });
  // Tarjetas que enlazan con un capítulo o con una página
  document.querySelectorAll('[data-cap]').forEach((node) => { node.textContent = label[node.parentNode.hash.slice(1)]; });
  document.querySelectorAll('[data-pag]').forEach((node) => { node.textContent = `Página ${pg(node.parentNode.hash.slice(1))}`; });
  const box = '<span class="box"></span>';
  document.querySelectorAll('.tests tbody tr').forEach((tr) => tr.insertAdjacentHTML('beforeend', `<td>${box}Sí &nbsp;${box}No</td>`));
  document.querySelectorAll('[data-box]').forEach((node) => node.insertAdjacentHTML('afterbegin', box));
  document.querySelectorAll('[data-scale]').forEach((node) => { node.innerHTML = `<div class="scale">${[1, 2, 3, 4, 5].map((n) => `<span>${n}</span>`).join('')}</div>`; });
  let figure = 0;
  document.querySelectorAll('figcaption').forEach((node) => node.insertAdjacentHTML('afterbegin', `<b>Figura ${(figure += 1)}.</b> `));
  const style = document.createElement('style');
  style.textContent = css;
  document.head.append(style);
  document.querySelectorAll('[data-pin]').forEach((node) => {
    const [x, y] = node.dataset.pin.split(',').map(Number);
    node.className = 'pin';
    node.style.left = `${(x / Number(node.parentNode.dataset.w)) * 100}%`;
    node.style.top = `${(y / Number(node.parentNode.dataset.h)) * 100}%`;
  });
})();
