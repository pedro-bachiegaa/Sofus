// Aba Tarefas — lista única (tarefas_store.py): o que antes eram "Lista" e
// "Agendadas" juntos. A lista fica enxuta (título + o essencial); tocar
// num card abre os detalhes (propriedades, subtarefas, atualizações e
// timeline). Busca/filtro/ordenação rodam aqui no navegador: é uma pessoa
// só, a lista inteira cabe numa resposta.
//
// IIFE de propósito: main.js e este arquivo são scripts clássicos no mesmo
// escopo global, e um `const` com o mesmo nome nos dois derrubaria a página.
// Só loadTarefas e formatarQuandoTarefa ficam globais (main.js chama).
(() => {
  const STATUS = { a_fazer: "A fazer", em_andamento: "Em andamento", bloqueada: "Bloqueada", concluida: "Concluída" };
  const PRIORIDADES = { alta: "Alta", media: "Média", baixa: "Baixa" };
  const PESO_PRIORIDADE = { alta: 0, media: 1, baixa: 2 };
  const DIAS_SEMANA_LABEL = ["segunda", "terça", "quarta", "quinta", "sexta", "sábado", "domingo"];

  const view = document.getElementById("tarefas-view");
  const listaView = document.getElementById("tf-lista-view");
  const detalheView = document.getElementById("tf-detalhe-view");
  const listaEl = document.getElementById("tf-lista");
  const novaForm = document.getElementById("tf-nova-form");
  const novaInput = document.getElementById("tf-nova-input");
  const buscaInput = document.getElementById("tf-busca");
  const filtrosBotao = document.getElementById("tf-filtros-botao");
  const filtrosPainel = document.getElementById("tf-filtros");
  const filtroStatus = document.getElementById("tf-filtro-status");
  const filtroPrioridade = document.getElementById("tf-filtro-prioridade");
  const filtroCategoria = document.getElementById("tf-filtro-categoria");
  const filtroPrazo = document.getElementById("tf-filtro-prazo");
  const ordenacao = document.getElementById("tf-ordem");
  const concluidasBotao = document.getElementById("tf-concluidas-botao");
  const concluidasLista = document.getElementById("tf-concluidas");
  const categoriasDatalist = document.getElementById("tf-categorias");

  let tarefas = [];
  let concluidas = [];
  let concluidasAbertas = false;
  let detalheAberto = null; // id da tarefa aberta, ou null na lista

  // ── Utilitários ───────────────────────────────────────────────────────
  function el(tag, classe, texto) {
    const e = document.createElement(tag);
    if (classe) e.className = classe;
    if (texto !== undefined && texto !== null) e.textContent = texto;
    return e;
  }

  // Data/hora do servidor vem em UTC com microssegundos; Safari antigo
  // não lê mais de 3 casas de fração, então corta antes.
  function lerData(iso) {
    return new Date(String(iso).replace(/(\.\d{3})\d+/, "$1"));
  }

  // Prazo só com data ("2026-10-20") — new Date() leria como UTC e no
  // Brasil viraria o dia anterior. Só data vence no fim do dia.
  function prazoComoData(prazo) {
    if (!prazo) return null;
    if (prazo.length === 10) {
      const [a, m, d] = prazo.split("-").map(Number);
      return new Date(a, m - 1, d, 23, 59);
    }
    return new Date(prazo);
  }

  function formatarPrazo(prazo) {
    const d = prazoComoData(prazo);
    if (!d) return "";
    const hoje = new Date();
    const amanha = new Date(hoje.getFullYear(), hoje.getMonth(), hoje.getDate() + 1);
    let dia;
    if (d.toDateString() === hoje.toDateString()) dia = "hoje";
    else if (d.toDateString() === amanha.toDateString()) dia = "amanhã";
    else dia = d.toLocaleDateString("pt-BR", { day: "2-digit", month: "2-digit" });
    return prazo.length === 10 ? dia : `${dia} ${d.toLocaleTimeString("pt-BR", { hour: "2-digit", minute: "2-digit" })}`;
  }

  function formatarMomento(iso) {
    return lerData(iso).toLocaleString("pt-BR", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" });
  }

  // Lembrete = linha de `tasks` (tasks.py) ligada à tarefa: por horário,
  // recorrente ou por evento ("quando eu chegar em casa").
  function formatarQuandoTarefa(lembrete) {
    if (lembrete.trigger_type === "event") {
      let dados = {};
      try {
        dados = JSON.parse(lembrete.trigger_data || "{}");
      } catch {
        dados = {};
      }
      const local = dados.local || "casa";
      const gatilho = dados.evento === "saida" ? `ao sair de ${local}` : `ao chegar em ${local}`;
      return dados.recorrente ? `${gatilho} (sempre)` : gatilho;
    }
    let texto = new Date(lembrete.due_at).toLocaleString("pt-BR", {
      day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit",
    });
    if (lembrete.recurrence) {
      try {
        const rec = JSON.parse(lembrete.recurrence);
        if (rec.tipo === "diaria") texto += " (todo dia)";
        else if (rec.tipo === "intervalo") texto += ` (a cada ${rec.dias} dias)`;
        else if (rec.tipo === "semanal") texto += ` (toda ${rec.dias_semana.map((d) => DIAS_SEMANA_LABEL[d]).join(", ")})`;
        else if (rec.tipo === "mensal") texto += ` (todo dia ${rec.dia_mes} do mês)`;
      } catch {
        // recorrência mal-formada não derruba o resto
      }
    }
    return texto;
  }
  window.formatarQuandoTarefa = formatarQuandoTarefa;

  // corpo FormData = upload de anexo: o navegador põe o Content-Type
  // multipart com o boundary sozinho.
  async function api(metodo, caminho, corpo) {
    const ehForm = corpo instanceof FormData;
    const opcoes = { method: metodo, headers: authHeaders(corpo && !ehForm ? { "Content-Type": "application/json" } : {}) };
    if (corpo) opcoes.body = ehForm ? corpo : JSON.stringify(corpo);
    const resposta = await fetch(caminho, opcoes);
    if (!resposta.ok) {
      let detalhe = "";
      try {
        detalhe = (await resposta.json()).detail || "";
      } catch {
        // sem corpo JSON
      }
      throw new Error(detalhe || `erro ${resposta.status}`);
    }
    return resposta.json();
  }

  function progresso(feitas, total) {
    const wrap = el("span", "tf-progresso");
    const barra = el("span", "tf-progresso-barra");
    const cheio = el("span", "tf-progresso-cheio");
    cheio.style.width = `${total ? Math.round((feitas / total) * 100) : 0}%`;
    barra.appendChild(cheio);
    wrap.appendChild(barra);
    wrap.appendChild(el("span", "tf-progresso-num", `${feitas}/${total}`));
    return wrap;
  }

  // ── Lista ─────────────────────────────────────────────────────────────
  function passaNosFiltros(t) {
    const busca = buscaInput.value.trim().toLowerCase();
    if (busca && !`${t.titulo} ${t.descricao || ""}`.toLowerCase().includes(busca)) return false;
    if (filtroStatus.value && t.status !== filtroStatus.value) return false;
    if (filtroPrioridade.value && t.prioridade !== filtroPrioridade.value) return false;
    if (filtroCategoria.value && (t.categoria || "") !== filtroCategoria.value) return false;
    const p = filtroPrazo.value;
    if (p) {
      const d = prazoComoData(t.prazo);
      const agora = new Date();
      if (p === "atrasadas" && !t.atrasada) return false;
      if (p === "sem" && d) return false;
      if (p === "hoje" && (!d || d.toDateString() !== agora.toDateString())) return false;
      if (p === "semana" && (!d || d - agora > 7 * 86400000)) return false;
    }
    return true;
  }

  function comparar(a, b) {
    const pa = prazoComoData(a.prazo);
    const pb = prazoComoData(b.prazo);
    const porPrazo = (pa ? pa.getTime() : Infinity) - (pb ? pb.getTime() : Infinity);
    if (ordenacao.value === "criacao") return b.id - a.id;
    if (ordenacao.value === "vencimento") return porPrazo || PESO_PRIORIDADE[a.prioridade] - PESO_PRIORIDADE[b.prioridade] || a.id - b.id;
    // padrão: atrasadas no topo, depois prioridade, depois prazo
    return (b.atrasada - a.atrasada) || PESO_PRIORIDADE[a.prioridade] - PESO_PRIORIDADE[b.prioridade] || porPrazo || a.id - b.id;
  }

  function card(t) {
    const item = el("div", `tf-card tf-prio-${t.prioridade}`);
    if (t.atrasada) item.classList.add("tf-atrasada");
    if (t.status === "concluida") item.classList.add("tf-feita");

    const check = el("button", "tf-check");
    check.type = "button";
    check.setAttribute("aria-label", t.status === "concluida" ? "Reabrir" : "Concluir");
    check.textContent = t.status === "concluida" ? "✓" : "";
    check.addEventListener("click", async (ev) => {
      ev.stopPropagation();
      check.disabled = true;
      try {
        await api("PATCH", `/api/tarefas/${t.id}`, { status: t.status === "concluida" ? "a_fazer" : "concluida" });
        await loadTarefas();
      } catch {
        check.disabled = false;
      }
    });

    const corpo = el("div", "tf-card-corpo");
    corpo.appendChild(el("span", "tf-card-titulo", t.titulo));
    const meta = el("div", "tf-card-meta");
    if (t.status !== "a_fazer" && t.status !== "concluida") meta.appendChild(el("span", `tf-status tf-status-${t.status}`, STATUS[t.status]));
    if (t.prazo) {
      const prazo = el("span", "tf-meta-prazo", formatarPrazo(t.prazo));
      meta.appendChild(prazo);
      if (t.atrasada) meta.appendChild(el("span", "tag-atrasado", "atrasada"));
    }
    if (t.lembrete) meta.appendChild(el("span", "tf-meta-lembrete", `⏰ ${formatarQuandoTarefa(t.lembrete)}`));
    if (t.aguardando && t.aguardando.length) {
      meta.appendChild(el("span", "tf-meta-aguarda", `aguarda ${t.aguardando.map((id) => `#${id}`).join(", ")}`));
    }
    if (t.categoria) meta.appendChild(el("span", "tf-meta-cat", t.categoria));
    if (t.subtarefas_total) meta.appendChild(progresso(t.subtarefas_feitas, t.subtarefas_total));
    if (meta.children.length) corpo.appendChild(meta);

    item.appendChild(check);
    item.appendChild(corpo);
    item.addEventListener("click", () => abrirDetalhe(t.id));
    return item;
  }

  function renderLista() {
    const visiveis = tarefas.filter(passaNosFiltros).sort(comparar);
    listaEl.innerHTML = "";
    if (!visiveis.length) {
      listaEl.appendChild(el("p", "hint", tarefas.length ? "Nenhuma tarefa com esses filtros." : "Nenhuma tarefa pendente."));
    }
    for (const t of visiveis) listaEl.appendChild(card(t));

    const ativos = [filtroStatus, filtroPrioridade, filtroCategoria, filtroPrazo].filter((s) => s.value).length;
    filtrosBotao.textContent = ativos ? `Filtros (${ativos})` : "Filtros";
    filtrosBotao.classList.toggle("tf-ativo", ativos > 0);

    concluidasLista.innerHTML = "";
    if (concluidasAbertas) {
      const busca = buscaInput.value.trim().toLowerCase();
      const feitas = concluidas
        .filter((t) => !busca || `${t.titulo} ${t.descricao || ""}`.toLowerCase().includes(busca))
        .sort((a, b) => lerData(b.concluida_em || b.criado_em) - lerData(a.concluida_em || a.criado_em));
      if (!feitas.length) concluidasLista.appendChild(el("p", "hint", "Nenhuma tarefa concluída."));
      for (const t of feitas) concluidasLista.appendChild(card(t));
    }
  }

  function atualizarOpcoesCategoria() {
    const usadas = [...new Set([...tarefas, ...concluidas].map((t) => t.categoria).filter(Boolean))].sort();
    const atual = filtroCategoria.value;
    filtroCategoria.innerHTML = '<option value="">Categoria</option>';
    for (const c of usadas) filtroCategoria.appendChild(new Option(c, c));
    filtroCategoria.value = usadas.includes(atual) ? atual : "";
  }

  async function loadTarefas() {
    try {
      tarefas = await api("GET", "/api/tarefas");
      if (concluidasAbertas) {
        concluidas = (await api("GET", "/api/tarefas?concluidas=true")).filter((t) => t.status === "concluida");
      }
      atualizarOpcoesCategoria();
      renderLista();
    } catch {
      // tarefas são um extra — não derruba o resto do app
    }
  }
  window.loadTarefas = loadTarefas;

  novaForm.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const titulo = novaInput.value.trim();
    if (!titulo) return;
    novaInput.disabled = true;
    try {
      await api("POST", "/api/tarefas", { titulo });
      novaInput.value = "";
      await loadTarefas();
    } finally {
      novaInput.disabled = false;
      novaInput.focus();
    }
  });

  buscaInput.addEventListener("input", renderLista);
  for (const s of [filtroStatus, filtroPrioridade, filtroCategoria, filtroPrazo, ordenacao]) s.addEventListener("change", renderLista);
  filtrosBotao.addEventListener("click", () => {
    filtrosPainel.hidden = !filtrosPainel.hidden;
  });
  concluidasBotao.addEventListener("click", async () => {
    concluidasAbertas = !concluidasAbertas;
    concluidasBotao.classList.toggle("tf-aberto", concluidasAbertas);
    await loadTarefas();
  });

  // ── Detalhe ───────────────────────────────────────────────────────────
  // As propriedades são montadas uma vez ao abrir; depois de cada
  // alteração só as partes que dependem do servidor (timeline,
  // subtarefas, datas) são redesenhadas — redesenhar os campos tiraria o
  // foco do que o Pedro estiver digitando.
  const d = {
    titulo: document.getElementById("tf-d-titulo"),
    status: document.getElementById("tf-d-status"),
    prioridade: document.getElementById("tf-d-prioridade"),
    categoria: document.getElementById("tf-d-categoria"),
    prazoData: document.getElementById("tf-d-prazo-data"),
    prazoHora: document.getElementById("tf-d-prazo-hora"),
    prazoLimpar: document.getElementById("tf-d-prazo-limpar"),
    descricao: document.getElementById("tf-d-descricao"),
    datas: document.getElementById("tf-d-datas"),
    lembretes: document.getElementById("tf-d-lembretes"),
    lemForm: document.getElementById("tf-d-lem-form"),
    lemInput: document.getElementById("tf-d-lem-input"),
    lemCalendario: document.getElementById("tf-d-lem-calendario"),
    lemData: document.getElementById("tf-d-lem-data"),
    deps: document.getElementById("tf-d-deps"),
    depAdd: document.getElementById("tf-d-dep-add"),
    bloqueia: document.getElementById("tf-d-bloqueia"),
    anexos: document.getElementById("tf-d-anexos"),
    anexoInput: document.getElementById("tf-d-anexo-input"),
    linkBotao: document.getElementById("tf-d-link-botao"),
    linkForm: document.getElementById("tf-d-link-form"),
    linkInput: document.getElementById("tf-d-link-input"),
    comArquivo: document.getElementById("tf-d-com-arquivo"),
    comArquivoNome: document.getElementById("tf-d-com-arquivo-nome"),
    preview: document.getElementById("tf-preview"),
    previewImg: document.getElementById("tf-preview-img"),
    previewFechar: document.getElementById("tf-preview-fechar"),
    subProgresso: document.getElementById("tf-d-sub-progresso"),
    subtarefas: document.getElementById("tf-d-subtarefas"),
    subForm: document.getElementById("tf-d-sub-form"),
    subInput: document.getElementById("tf-d-sub-input"),
    timeline: document.getElementById("tf-d-timeline"),
    comForm: document.getElementById("tf-d-com-form"),
    comInput: document.getElementById("tf-d-com-input"),
    erro: document.getElementById("tf-d-erro"),
    ia: document.getElementById("tf-d-ia"),
    iaTexto: document.getElementById("tf-d-ia-texto"),
    iaEdicao: document.getElementById("tf-d-ia-edicao"),
    iaMotivo: document.getElementById("tf-d-ia-motivo"),
    iaAceitar: document.getElementById("tf-d-ia-aceitar"),
    iaEditar: document.getElementById("tf-d-ia-editar"),
    iaIgnorar: document.getElementById("tf-d-ia-ignorar"),
    voltar: document.getElementById("tf-d-voltar"),
    excluir: document.getElementById("tf-d-excluir"),
  };

  function mostrarErro(e) {
    d.erro.textContent = `Não consegui salvar: ${e.message}`;
    d.erro.hidden = false;
  }

  async function salvar(campos) {
    d.erro.hidden = true;
    try {
      renderPartes(await api("PATCH", `/api/tarefas/${detalheAberto}`, campos));
    } catch (e) {
      mostrarErro(e);
    }
  }

  async function abrirDetalhe(id) {
    let t;
    try {
      t = await api("GET", `/api/tarefas/${id}`);
    } catch {
      return;
    }
    detalheAberto = id;
    d.titulo.value = t.titulo;
    d.status.value = t.status;
    d.prioridade.value = t.prioridade;
    d.categoria.value = t.categoria || "";
    d.prazoData.value = t.prazo ? t.prazo.slice(0, 10) : "";
    d.prazoHora.value = t.prazo && t.prazo.length > 10 ? t.prazo.slice(11, 16) : "";
    d.descricao.value = t.descricao || "";
    d.erro.hidden = true;
    d.subInput.value = "";
    d.comInput.value = "";
    d.lemInput.value = "";
    d.lemData.value = "";
    d.lemData.hidden = true;
    d.linkInput.value = "";
    d.linkForm.hidden = true;
    d.comArquivo.value = "";
    d.comArquivoNome.textContent = "";
    esconderProximaAcao();
    renderPartes(t);
    agendarProximaAcao(0);
    listaView.hidden = true;
    detalheView.hidden = false;
    view.scrollIntoView({ block: "start" });
    try {
      const cats = await api("GET", "/api/tarefas/categorias");
      categoriasDatalist.innerHTML = "";
      for (const c of cats) categoriasDatalist.appendChild(new Option(c));
    } catch {
      // sem sugestão de categoria, o campo continua aceitando texto livre
    }
  }

  function fecharDetalhe() {
    clearTimeout(timerProximaAcao);
    esconderProximaAcao();
    detalheAberto = null;
    detalheView.hidden = true;
    listaView.hidden = false;
    loadTarefas();
  }

  function renderPartes(t) {
    d.datas.textContent =
      `Criada ${formatarMomento(t.criado_em)}` + (t.concluida_em ? ` · Concluída ${formatarMomento(t.concluida_em)}` : "");
    d.prazoData.classList.toggle("tf-atrasada-campo", !!t.atrasada);

    renderLembretes(t.lembretes, t.status === "concluida");
    renderDependencias(t);
    d.anexos.innerHTML = "";
    for (const a of t.anexos) d.anexos.appendChild(itemAnexo(a, true));
    renderSubtarefas(t.subtarefas);
    renderTimeline(t.timeline);
    // Mudou algo na tarefa: a sugestão pode ter ficado velha. Espera um
    // pouco (várias edições seguidas = uma chamada só); o servidor só
    // pergunta pra IA de novo se o contexto da tarefa mudou mesmo.
    if (!d.iaEdicao.hidden) return;
    agendarProximaAcao(2500);
  }

  // ── Próxima ação (tarefas_ia.py) ──────────────────────────────────────
  let timerProximaAcao = null;
  let sugestaoAtual = null;

  function esconderProximaAcao() {
    sugestaoAtual = null;
    d.ia.hidden = true;
    d.iaEdicao.hidden = true;
    d.iaTexto.hidden = false;
    d.iaEditar.hidden = false;
  }

  function agendarProximaAcao(ms) {
    clearTimeout(timerProximaAcao);
    timerProximaAcao = setTimeout(carregarProximaAcao, ms);
  }

  async function carregarProximaAcao() {
    const id = detalheAberto;
    if (id === null) return;
    let resposta;
    try {
      resposta = await api("GET", `/api/tarefas/${id}/proxima-acao`);
    } catch {
      return; // IA fora do ar: a tela segue sem sugestão
    }
    if (id !== detalheAberto || !d.iaEdicao.hidden) return; // trocou de tarefa ou está editando
    const p = resposta.proxima_acao;
    if (!p) {
      esconderProximaAcao();
      return;
    }
    sugestaoAtual = p.sugestao;
    d.iaTexto.textContent = p.sugestao;
    d.iaMotivo.textContent = p.motivo || "";
    d.iaMotivo.hidden = !p.motivo;
    d.ia.hidden = false;
  }

  d.iaEditar.addEventListener("click", () => {
    d.iaEdicao.value = sugestaoAtual || "";
    d.iaEdicao.hidden = false;
    d.iaTexto.hidden = true;
    d.iaEditar.hidden = true;
    d.iaEdicao.focus();
  });

  d.iaAceitar.addEventListener("click", async () => {
    const texto = d.iaEdicao.hidden ? sugestaoAtual : d.iaEdicao.value.trim();
    if (!texto) return;
    d.iaAceitar.disabled = true;
    try {
      const t = await api("POST", `/api/tarefas/${detalheAberto}/proxima-acao/aceitar`, { texto });
      esconderProximaAcao();
      renderPartes(t);
    } catch (e) {
      mostrarErro(e);
    } finally {
      d.iaAceitar.disabled = false;
    }
  });

  d.iaIgnorar.addEventListener("click", async () => {
    esconderProximaAcao();
    try {
      await api("POST", `/api/tarefas/${detalheAberto}/proxima-acao/ignorar`);
    } catch {
      // já sumiu da tela; na pior das hipóteses volta na próxima abertura
    }
  });

  // ── Lembretes (linhas de `tasks` ligadas à tarefa) ────────────────────
  function renderLembretes(lembretes, concluida) {
    d.lembretes.innerHTML = "";
    if (!lembretes.length) d.lembretes.appendChild(el("li", "hint", concluida ? "Tarefa concluída." : "Nenhum lembrete."));
    for (const l of lembretes) {
      const linha = el("li", "tf-lembrete");
      const texto = el("span", "tf-lembrete-texto", `⏰ ${formatarQuandoTarefa(l)}`);
      const reagendar = el("button", "tf-link", "reagendar");
      reagendar.type = "button";
      const cancelar = el("button", "tf-mini", "×");
      cancelar.type = "button";
      cancelar.setAttribute("aria-label", "Cancelar lembrete");
      linha.append(texto, reagendar, cancelar);

      cancelar.addEventListener("click", async () => {
        try {
          renderPartes(await api("DELETE", `/api/tarefa-lembretes/${l.id}`));
        } catch (e) {
          mostrarErro(e);
        }
      });
      reagendar.addEventListener("click", () => {
        const form = el("form", "tf-linha tf-lembrete-edicao");
        const campo = el("input", "tf-campo");
        campo.placeholder = "Novo horário: sexta 10h, 20/10 9h...";
        campo.autocomplete = "off";
        const ok = el("button", "tf-botao-p", "OK");
        ok.type = "submit";
        const voltar = el("button", "tf-mini", "×");
        voltar.type = "button";
        voltar.setAttribute("aria-label", "Cancelar");
        form.append(campo, ok, voltar);
        linha.replaceWith(form);
        campo.focus();
        voltar.addEventListener("click", () => form.replaceWith(linha));
        form.addEventListener("submit", async (ev) => {
          ev.preventDefault();
          if (!campo.value.trim()) return;
          try {
            renderPartes(await api("PATCH", `/api/tarefa-lembretes/${l.id}`, { quando: campo.value }));
            d.erro.hidden = true;
          } catch (e) {
            mostrarErro(e);
          }
        });
      });
      d.lembretes.appendChild(linha);
    }
  }

  // ── Dependências ──────────────────────────────────────────────────────
  function renderDependencias(t) {
    d.deps.innerHTML = "";
    for (const dep of t.dependencias) {
      const linha = el("li", dep.status === "concluida" ? "tf-dep tf-dep-feita" : "tf-dep");
      const nome = el("button", "tf-dep-nome", `#${dep.id} ${dep.titulo}`);
      nome.type = "button";
      nome.addEventListener("click", () => abrirDetalhe(dep.id));
      const situacao = el("span", "tf-dep-status", dep.status === "concluida" ? "✓" : STATUS[dep.status]);
      const remover = el("button", "tf-mini", "×");
      remover.type = "button";
      remover.setAttribute("aria-label", "Remover dependência");
      remover.addEventListener("click", async () => {
        try {
          renderPartes(await api("DELETE", `/api/tarefas/${detalheAberto}/dependencias/${dep.id}`));
        } catch (e) {
          mostrarErro(e);
        }
      });
      linha.append(nome, situacao, remover);
      d.deps.appendChild(linha);
    }
    // Opções: as pendentes já carregadas na lista, menos ela mesma e as
    // que já são dependência.
    const usadas = new Set([t.id, ...t.dependencias.map((x) => x.id)]);
    d.depAdd.innerHTML = '<option value="">+ Esta tarefa depende de...</option>';
    for (const outra of tarefas) {
      if (!usadas.has(outra.id)) d.depAdd.appendChild(new Option(`#${outra.id} ${outra.titulo}`, outra.id));
    }
    d.depAdd.hidden = d.depAdd.options.length <= 1;
    d.bloqueia.hidden = !t.bloqueia.length;
    d.bloqueia.textContent = t.bloqueia.length
      ? `Esperando por esta: ${t.bloqueia.map((x) => `#${x.id} ${x.titulo}`).join(", ")}`
      : "";
  }

  // ── Anexos ────────────────────────────────────────────────────────────
  function formatarTamanho(bytes) {
    if (!bytes) return "";
    if (bytes < 1024) return `${bytes} B`;
    if (bytes < 1024 * 1024) return `${Math.round(bytes / 1024)} KB`;
    return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
  }

  // Arquivo baixado com fetch (o token vai no header — um link direto no
  // app instalado do iPhone nem sempre leva o cookie). Imagem abre aqui
  // mesmo; o resto vai pro visualizador do celular.
  async function abrirAnexo(a) {
    try {
      const resposta = await fetch(`/api/anexos/${a.id}/arquivo`, { headers: authHeaders() });
      if (!resposta.ok) throw new Error(`erro ${resposta.status}`);
      const url = URL.createObjectURL(await resposta.blob());
      if ((a.mime || "").startsWith("image/")) {
        d.previewImg.src = url;
        d.preview.hidden = false;
        return;
      }
      const link = el("a");
      link.href = url;
      link.download = a.nome;
      document.body.appendChild(link);
      link.click();
      link.remove();
      setTimeout(() => URL.revokeObjectURL(url), 60000);
    } catch (e) {
      mostrarErro(new Error(`não consegui abrir o anexo (${e.message})`));
    }
  }

  function itemAnexo(a, removivel) {
    const linha = el("li", "tf-anexo");
    let nome;
    if (a.tipo === "link") {
      nome = el("a", "tf-anexo-nome", `🔗 ${a.nome}`);
      nome.href = a.url;
      nome.target = "_blank";
      nome.rel = "noopener noreferrer";
    } else {
      const icone = (a.mime || "").startsWith("image/") ? "🖼" : "📄";
      nome = el("button", "tf-anexo-nome", `${icone} ${a.nome}`);
      nome.type = "button";
      nome.addEventListener("click", () => abrirAnexo(a));
    }
    linha.appendChild(nome);
    if (a.tamanho) linha.appendChild(el("span", "tf-anexo-tamanho", formatarTamanho(a.tamanho)));
    if (removivel) {
      const remover = el("button", "tf-mini", "×");
      remover.type = "button";
      remover.setAttribute("aria-label", "Remover anexo");
      remover.addEventListener("click", async () => {
        if (!confirm(`Remover "${a.nome}" da tarefa?`)) return;
        try {
          renderPartes(await api("DELETE", `/api/anexos/${a.id}`));
        } catch (e) {
          mostrarErro(e);
        }
      });
      linha.appendChild(remover);
    }
    return linha;
  }

  async function enviarArquivo(arquivo, comentarioId) {
    const form = new FormData();
    form.append("arquivo", arquivo, arquivo.name);
    if (comentarioId) form.append("comentario_id", comentarioId);
    return api("POST", `/api/tarefas/${detalheAberto}/anexos`, form);
  }

  function renderSubtarefas(subs) {
    const feitas = subs.filter((s) => s.concluida).length;
    d.subProgresso.innerHTML = "";
    if (subs.length) d.subProgresso.appendChild(progresso(feitas, subs.length));
    d.subtarefas.innerHTML = "";
    for (const s of subs) {
      const linha = el("li", s.concluida ? "tf-sub tf-sub-feita" : "tf-sub");
      const caixa = el("input");
      caixa.type = "checkbox";
      caixa.checked = !!s.concluida;
      caixa.addEventListener("change", async () => {
        try {
          renderPartes(await api("PATCH", `/api/subtarefas/${s.id}`, { concluida: caixa.checked }));
        } catch (e) {
          mostrarErro(e);
        }
      });
      const texto = el("input", "tf-sub-texto");
      texto.value = s.texto;
      texto.addEventListener("change", async () => {
        try {
          renderPartes(await api("PATCH", `/api/subtarefas/${s.id}`, { texto: texto.value }));
        } catch (e) {
          mostrarErro(e);
        }
      });
      const remover = el("button", "tf-mini", "×");
      remover.type = "button";
      remover.setAttribute("aria-label", "Remover subtarefa");
      remover.addEventListener("click", async () => {
        try {
          await api("DELETE", `/api/subtarefas/${s.id}`);
          renderPartes(await api("GET", `/api/tarefas/${detalheAberto}`));
        } catch (e) {
          mostrarErro(e);
        }
      });
      linha.append(caixa, texto, remover);
      d.subtarefas.appendChild(linha);
    }
  }

  function renderTimeline(itens) {
    d.timeline.innerHTML = "";
    if (!itens.length) d.timeline.appendChild(el("li", "hint", "Sem histórico ainda."));
    for (const i of itens) {
      if (i.tipo === "evento") {
        const linha = el("li", "tf-evento");
        linha.append(el("span", "tf-evento-quando", formatarMomento(i.criado_em)), el("span", "tf-evento-texto", i.texto));
        d.timeline.appendChild(linha);
        continue;
      }
      const com = el("li", "tf-comentario");
      const topo = el("div", "tf-com-topo");
      topo.appendChild(el("span", "tf-com-quando", formatarMomento(i.criado_em) + (i.editado_em ? " · editado" : "")));
      const editar = el("button", "tf-link", "editar");
      editar.type = "button";
      const apagar = el("button", "tf-link", "apagar");
      apagar.type = "button";
      topo.append(editar, apagar);
      const texto = el("p", "tf-com-texto", i.texto);
      com.append(topo, texto);
      if (i.anexos && i.anexos.length) {
        const lista = el("ul", "tf-anexos tf-com-anexos");
        for (const a of i.anexos) lista.appendChild(itemAnexo(a, false));
        com.appendChild(lista);
      }

      editar.addEventListener("click", () => {
        const area = el("textarea", "tf-campo");
        area.value = i.texto;
        area.rows = 3;
        const salvarBotao = el("button", "tf-botao-p", "Salvar");
        salvarBotao.type = "button";
        const cancelar = el("button", "tf-link", "cancelar");
        cancelar.type = "button";
        const acoes = el("div", "tf-com-acoes");
        acoes.append(salvarBotao, cancelar);
        texto.replaceWith(area);
        topo.hidden = true;
        com.appendChild(acoes);
        area.focus();
        cancelar.addEventListener("click", () => renderTimeline(itens));
        salvarBotao.addEventListener("click", async () => {
          try {
            await api("PATCH", `/api/comentarios/${i.id}`, { texto: area.value });
            renderPartes(await api("GET", `/api/tarefas/${detalheAberto}`));
          } catch (e) {
            mostrarErro(e);
          }
        });
      });
      apagar.addEventListener("click", async () => {
        if (!confirm("Apagar este comentário?")) return;
        try {
          await api("DELETE", `/api/comentarios/${i.id}`);
          renderPartes(await api("GET", `/api/tarefas/${detalheAberto}`));
        } catch (e) {
          mostrarErro(e);
        }
      });
      d.timeline.appendChild(com);
    }
  }

  function prazoDosCampos() {
    if (!d.prazoData.value) return null;
    return d.prazoHora.value ? `${d.prazoData.value}T${d.prazoHora.value}` : d.prazoData.value;
  }

  d.titulo.addEventListener("change", () => salvar({ titulo: d.titulo.value }));
  d.status.addEventListener("change", () => salvar({ status: d.status.value }));
  d.prioridade.addEventListener("change", () => salvar({ prioridade: d.prioridade.value }));
  d.categoria.addEventListener("change", () => salvar({ categoria: d.categoria.value || null }));
  d.descricao.addEventListener("change", () => salvar({ descricao: d.descricao.value }));
  d.prazoData.addEventListener("change", () => salvar({ prazo: prazoDosCampos() }));
  d.prazoHora.addEventListener("change", () => {
    if (d.prazoData.value) salvar({ prazo: prazoDosCampos() });
  });
  d.prazoLimpar.addEventListener("click", () => {
    d.prazoData.value = "";
    d.prazoHora.value = "";
    salvar({ prazo: null });
  });

  d.subForm.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const texto = d.subInput.value.trim();
    if (!texto) return;
    try {
      renderPartes(await api("POST", `/api/tarefas/${detalheAberto}/subtarefas`, { texto }));
      d.subInput.value = "";
    } catch (e) {
      mostrarErro(e);
    }
  });

  d.comArquivo.addEventListener("change", () => {
    const arquivo = d.comArquivo.files[0];
    d.comArquivoNome.textContent = arquivo ? arquivo.name : "";
  });

  d.comForm.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const arquivo = d.comArquivo.files[0];
    // Só arquivo, sem texto: o comentário leva o nome dele.
    const texto = d.comInput.value.trim() || (arquivo ? `📎 ${arquivo.name}` : "");
    if (!texto) return;
    try {
      let t = await api("POST", `/api/tarefas/${detalheAberto}/comentarios`, { texto });
      d.comInput.value = "";
      if (arquivo) t = await enviarArquivo(arquivo, t.comentario_id);
      d.comArquivo.value = "";
      d.comArquivoNome.textContent = "";
      renderPartes(t);
    } catch (e) {
      mostrarErro(e);
    }
  });

  // Lembrete: texto livre ("amanhã 14h") ou o seletor de data/hora 📅.
  d.lemCalendario.addEventListener("click", () => {
    d.lemData.hidden = !d.lemData.hidden;
    if (!d.lemData.hidden) d.lemData.focus();
  });
  d.lemForm.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const quando = !d.lemData.hidden && d.lemData.value ? d.lemData.value : d.lemInput.value.trim();
    if (!quando) return;
    try {
      renderPartes(await api("POST", `/api/tarefas/${detalheAberto}/lembretes`, { quando }));
      d.lemInput.value = "";
      d.lemData.value = "";
      d.lemData.hidden = true;
      d.erro.hidden = true;
    } catch (e) {
      mostrarErro(e);
    }
  });

  d.depAdd.addEventListener("change", async () => {
    const id = Number(d.depAdd.value);
    if (!id) return;
    try {
      renderPartes(await api("POST", `/api/tarefas/${detalheAberto}/dependencias`, { depende_de: id }));
    } catch (e) {
      mostrarErro(e);
      d.depAdd.value = "";
    }
  });

  d.anexoInput.addEventListener("change", async () => {
    const arquivo = d.anexoInput.files[0];
    if (!arquivo) return;
    try {
      renderPartes(await enviarArquivo(arquivo));
    } catch (e) {
      mostrarErro(e);
    } finally {
      d.anexoInput.value = "";
    }
  });
  d.linkBotao.addEventListener("click", () => {
    d.linkForm.hidden = !d.linkForm.hidden;
    if (!d.linkForm.hidden) d.linkInput.focus();
  });
  d.linkForm.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    let url = d.linkInput.value.trim();
    if (!url) return;
    if (!/^https?:\/\//i.test(url)) url = `https://${url}`;
    try {
      renderPartes(await api("POST", `/api/tarefas/${detalheAberto}/links`, { url }));
      d.linkInput.value = "";
      d.linkForm.hidden = true;
    } catch (e) {
      mostrarErro(e);
    }
  });

  d.previewFechar.addEventListener("click", () => {
    d.preview.hidden = true;
    URL.revokeObjectURL(d.previewImg.src);
    d.previewImg.removeAttribute("src");
  });

  d.voltar.addEventListener("click", fecharDetalhe);
  d.excluir.addEventListener("click", async () => {
    if (!confirm(`Excluir a tarefa "${d.titulo.value}"? Os lembretes dela também param.`)) return;
    try {
      await api("DELETE", `/api/tarefas/${detalheAberto}`);
      fecharDetalhe();
    } catch (e) {
      mostrarErro(e);
    }
  });
})();
