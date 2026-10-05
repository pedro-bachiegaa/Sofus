import sqlite3
from datetime import datetime, timedelta, timezone

from config import DB_PATH


def get_connection() -> sqlite3.Connection:
    # timeout=10: sem isso, o padrão do sqlite3 é falhar IMEDIATAMENTE com
    # "database is locked" se outro processo tiver uma escrita em
    # andamento no exato instante — real desde que o widget.py ganhou uma
    # thread de fundo escrevendo no mesmo banco (lembretes/contas fixas/
    # agenda) a cada minuto, rodando num processo separado do servidor
    # mobile. Com timeout, o sqlite3 espera e tenta de novo em vez de
    # explodir na primeira colisão.
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    conn = get_connection()
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            role TEXT NOT NULL,
            content TEXT NOT NULL,
            created_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS memories (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            content TEXT NOT NULL,
            created_at TEXT NOT NULL
        )
        """
    )
    conn.commit()
    conn.close()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def save_message(role: str, content: str) -> None:
    conn = get_connection()
    conn.execute(
        "INSERT INTO messages (role, content, created_at) VALUES (?, ?, ?)",
        (role, content, _now()),
    )
    conn.commit()
    conn.close()


def get_all_messages() -> list[dict]:
    conn = get_connection()
    rows = conn.execute("SELECT role, content FROM messages ORDER BY id ASC").fetchall()
    conn.close()
    return [{"role": row["role"], "content": row["content"]} for row in rows]


def save_memory(content: str) -> None:
    conn = get_connection()
    conn.execute(
        "INSERT INTO memories (content, created_at) VALUES (?, ?)",
        (content, _now()),
    )
    conn.commit()
    conn.close()


def get_all_memories() -> list[str]:
    conn = get_connection()
    rows = conn.execute("SELECT content FROM memories ORDER BY id ASC").fetchall()
    conn.close()
    return [row["content"] for row in rows]


def count_messages() -> int:
    conn = get_connection()
    count = conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
    conn.close()
    return count


def count_memories() -> int:
    conn = get_connection()
    count = conn.execute("SELECT COUNT(*) FROM memories").fetchone()[0]
    conn.close()
    return count


def init_access_log_db() -> None:
    conn = get_connection()
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS access_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            occurred_at TEXT NOT NULL,
            identity TEXT NOT NULL,
            source_ip TEXT,
            action TEXT NOT NULL,
            detail TEXT,
            success INTEGER NOT NULL
        )
        """
    )
    conn.commit()
    conn.close()


def log_access(identity: str, source_ip: str | None, action: str, detail: str, success: bool) -> None:
    conn = get_connection()
    conn.execute(
        "INSERT INTO access_log (occurred_at, identity, source_ip, action, detail, success) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (_now(), identity, source_ip, action, detail, int(success)),
    )
    conn.commit()
    conn.close()


def init_downloads_db() -> None:
    conn = get_connection()
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS downloads (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            tipo TEXT NOT NULL,
            site TEXT NOT NULL,
            url TEXT NOT NULL,
            pasta TEXT NOT NULL,
            arquivos TEXT NOT NULL,
            created_at TEXT NOT NULL
        )
        """
    )
    conn.commit()
    conn.close()


def registrar_download(tipo: str, site: str, url: str, pasta: str, arquivos: list[str]) -> None:
    """tipo: "vídeo" ou "galeria". pasta: caminho relativo mostrado ao
    usuário (ex: "Videos/YouTube"). arquivos: nomes dos arquivos baixados
    nessa chamada. init_downloads_db() é chamado aqui (não só uma vez no
    app.py) porque widget.py roda sozinho, sem passar pela inicialização
    do servidor."""
    init_downloads_db()
    conn = get_connection()
    conn.execute(
        "INSERT INTO downloads (tipo, site, url, pasta, arquivos, created_at) VALUES (?, ?, ?, ?, ?, ?)",
        (tipo, site, url, pasta, "\n".join(arquivos), _now()),
    )
    conn.commit()
    conn.close()


def get_downloads_recentes(limite: int = 15) -> list[dict]:
    init_downloads_db()  # pode ser a primeira chamada da sessão, antes de qualquer download real
    conn = get_connection()
    rows = conn.execute(
        "SELECT tipo, site, pasta, arquivos, created_at FROM downloads ORDER BY id DESC LIMIT ?",
        (limite,),
    ).fetchall()
    conn.close()
    return [dict(row) for row in rows]


def init_eventos_alarme_db() -> None:
    conn = get_connection()
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS eventos_alarme (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            detectado_em TEXT NOT NULL,
            video_path TEXT
        )
        """
    )
    conn.commit()
    conn.close()


# ── Sensor e alarme compartilhados entre as máquinas ─────────────────────
# O Arduino fica no notebook, mas o PC (widget) e o celular também
# perguntam "tem movimento?" e armam o alarme — e o estado morava só na
# memória de quem abre a porta serial. Uma linha só em cada tabela.

def init_sensor_alarme_db() -> None:
    conn = get_connection()
    conn.execute(
        "CREATE TABLE IF NOT EXISTS sensor_estado (id INTEGER PRIMARY KEY CHECK (id = 1), "
        "conectado INTEGER, sistema_ativo INTEGER, movimento INTEGER, "
        "ultima_deteccao TEXT, atualizado_em TEXT)"
    )
    conn.execute(
        "CREATE TABLE IF NOT EXISTS alarme_estado (id INTEGER PRIMARY KEY CHECK (id = 1), "
        "armado INTEGER NOT NULL, alterado_em TEXT)"
    )
    conn.commit()
    conn.close()


def salvar_estado_sensor(conectado: bool, sistema_ativo, movimento, ultima_deteccao: str | None) -> None:
    init_sensor_alarme_db()
    def _int(v):
        return None if v is None else int(bool(v))
    conn = get_connection()
    conn.execute(
        "INSERT OR REPLACE INTO sensor_estado (id, conectado, sistema_ativo, movimento, ultima_deteccao, atualizado_em) "
        "VALUES (1, ?, ?, ?, ?, ?)",
        (int(conectado), _int(sistema_ativo), _int(movimento), ultima_deteccao, _now()),
    )
    conn.commit()
    conn.close()


def ler_estado_sensor() -> dict | None:
    init_sensor_alarme_db()
    conn = get_connection()
    row = conn.execute("SELECT * FROM sensor_estado WHERE id = 1").fetchone()
    conn.close()
    return dict(row) if row else None


def definir_alarme_armado(armado: bool) -> None:
    init_sensor_alarme_db()
    conn = get_connection()
    conn.execute(
        "INSERT OR REPLACE INTO alarme_estado (id, armado, alterado_em) VALUES (1, ?, ?)",
        (int(armado), _now()),
    )
    conn.commit()
    conn.close()


def alarme_esta_armado() -> bool:
    init_sensor_alarme_db()
    conn = get_connection()
    row = conn.execute("SELECT armado FROM alarme_estado WHERE id = 1").fetchone()
    conn.close()
    return bool(row and row["armado"])


def registrar_evento_alarme(detectado_em: str) -> int:
    """Chamado assim que o alarme dispara (ver alarme.py), ANTES da
    gravação de 15s terminar — video_path começa NULL e só é preenchido
    depois (atualizar_video_evento_alarme), pra "guardar no histórico" não
    depender de esperar o vídeo inteiro."""
    init_eventos_alarme_db()
    conn = get_connection()
    cursor = conn.execute(
        "INSERT INTO eventos_alarme (detectado_em, video_path) VALUES (?, NULL)",
        (detectado_em,),
    )
    conn.commit()
    evento_id = cursor.lastrowid
    conn.close()
    return evento_id


def atualizar_video_evento_alarme(evento_id: int, video_path: str) -> None:
    conn = get_connection()
    conn.execute("UPDATE eventos_alarme SET video_path = ? WHERE id = ?", (video_path, evento_id))
    conn.commit()
    conn.close()


def get_evento_alarme(evento_id: int) -> dict | None:
    init_eventos_alarme_db()
    conn = get_connection()
    row = conn.execute(
        "SELECT id, detectado_em, video_path FROM eventos_alarme WHERE id = ?", (evento_id,)
    ).fetchone()
    conn.close()
    return dict(row) if row else None


def get_eventos_alarme_recentes(limite: int = 15) -> list[dict]:
    init_eventos_alarme_db()
    conn = get_connection()
    rows = conn.execute(
        "SELECT id, detectado_em, video_path FROM eventos_alarme ORDER BY id DESC LIMIT ?",
        (limite,),
    ).fetchall()
    conn.close()
    return [dict(row) for row in rows]


def init_lembretes_db() -> None:
    conn = get_connection()
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS lembretes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            texto TEXT NOT NULL,
            quando TEXT NOT NULL,
            criado_em TEXT NOT NULL,
            notificado_desktop INTEGER NOT NULL DEFAULT 0,
            confirmado_mobile INTEGER NOT NULL DEFAULT 0
        )
        """
    )
    # ADD COLUMN em cima de CREATE TABLE IF NOT EXISTS porque o banco do
    # Pedro já tinha a tabela `lembretes` antes do Web Push existir — sem
    # isso, quem já usava lembretes ficaria com um banco desatualizado pra
    # sempre (CREATE TABLE IF NOT EXISTS não altera tabela já existente).
    try:
        conn.execute("ALTER TABLE lembretes ADD COLUMN push_notificado INTEGER NOT NULL DEFAULT 0")
    except sqlite3.OperationalError:
        pass  # coluna já existe
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS push_subscriptions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            endpoint TEXT NOT NULL UNIQUE,
            p256dh TEXT NOT NULL,
            auth TEXT NOT NULL,
            criado_em TEXT NOT NULL
        )
        """
    )
    conn.commit()
    conn.close()


# `quando` é sempre horário LOCAL sem timezone (ex: "2026-08-28T15:00:00"),
# não UTC como `criado_em` — é o que o Pedro disse ("às 15h"), comparado
# direto contra datetime.now() local em lembretes.py. Único usuário, única
# máquina, então não vale a complexidade de converter timezone aqui.
def criar_lembrete(texto: str, quando_iso: str) -> int:
    init_lembretes_db()  # widget.py roda sozinho, sem passar pela inicialização do servidor
    conn = get_connection()
    cursor = conn.execute(
        "INSERT INTO lembretes (texto, quando, criado_em) VALUES (?, ?, ?)",
        (texto, quando_iso, _now()),
    )
    conn.commit()
    novo_id = cursor.lastrowid
    conn.close()
    return novo_id


def listar_lembretes_pendentes_desktop(agora_iso: str) -> list[dict]:
    """Lembretes cujo horário já chegou e ainda não geraram o toast do
    Windows — widget.py chama isso periodicamente."""
    init_lembretes_db()
    conn = get_connection()
    rows = conn.execute(
        "SELECT id, texto, quando FROM lembretes "
        "WHERE notificado_desktop = 0 AND quando <= ? ORDER BY quando ASC",
        (agora_iso,),
    ).fetchall()
    conn.close()
    return [dict(row) for row in rows]


def marcar_notificado_desktop(lembrete_id: int) -> None:
    conn = get_connection()
    conn.execute("UPDATE lembretes SET notificado_desktop = 1 WHERE id = ?", (lembrete_id,))
    conn.commit()
    conn.close()


def listar_lembretes_pendentes_push() -> list[dict]:
    """Lembretes que ainda não mandaram Web Push — lembretes.py confere em
    Python se já bateu a antecedência (quando - LEMBRETE_ANTECEDENCIA_PUSH_
    MINUTOS <= agora), mais simples que fazer aritmética de data no SQL."""
    init_lembretes_db()
    conn = get_connection()
    rows = conn.execute(
        "SELECT id, texto, quando FROM lembretes "
        "WHERE push_notificado = 0 AND confirmado_mobile = 0 ORDER BY quando ASC"
    ).fetchall()
    conn.close()
    return [dict(row) for row in rows]


def marcar_push_notificado(lembrete_id: int) -> None:
    conn = get_connection()
    conn.execute("UPDATE lembretes SET push_notificado = 1 WHERE id = ?", (lembrete_id,))
    conn.commit()
    conn.close()


def salvar_subscription_push(endpoint: str, p256dh: str, auth: str) -> None:
    """INSERT OR REPLACE pelo endpoint — cada dispositivo/navegador gera um
    endpoint próprio, então recadastrar (ex: depois de limpar dados do
    navegador) só atualiza a linha em vez de duplicar."""
    init_lembretes_db()
    conn = get_connection()
    conn.execute(
        "INSERT INTO push_subscriptions (endpoint, p256dh, auth, criado_em) VALUES (?, ?, ?, ?) "
        "ON CONFLICT(endpoint) DO UPDATE SET p256dh = excluded.p256dh, auth = excluded.auth",
        (endpoint, p256dh, auth, _now()),
    )
    conn.commit()
    conn.close()


def listar_subscriptions_push() -> list[dict]:
    init_lembretes_db()
    conn = get_connection()
    rows = conn.execute("SELECT endpoint, p256dh, auth FROM push_subscriptions").fetchall()
    conn.close()
    return [dict(row) for row in rows]


def remover_subscription_push(endpoint: str) -> None:
    """Chamado quando o navegador devolve 404/410 pro endpoint — a
    inscrição expirou ou foi revogada do lado do navegador, então não
    adianta tentar de novo."""
    conn = get_connection()
    conn.execute("DELETE FROM push_subscriptions WHERE endpoint = ?", (endpoint,))
    conn.commit()
    conn.close()


def listar_lembretes_pendentes(limite: int = 20) -> list[dict]:
    """TODOS os lembretes ainda não confirmados — futuros e vencidos
    juntos, ordenados por data. Usado por "quais são meus lembretes"
    (widget) e pela lista de lembretes do /mobile, que marca visualmente
    os já vencidos comparando `quando` com a hora atual."""
    init_lembretes_db()
    conn = get_connection()
    rows = conn.execute(
        "SELECT id, texto, quando FROM lembretes "
        "WHERE confirmado_mobile = 0 ORDER BY quando ASC LIMIT ?",
        (limite,),
    ).fetchall()
    conn.close()
    return [dict(row) for row in rows]


def confirmar_lembrete_mobile(lembrete_id: int) -> None:
    conn = get_connection()
    conn.execute("UPDATE lembretes SET confirmado_mobile = 1 WHERE id = ?", (lembrete_id,))
    conn.commit()
    conn.close()


def atualizar_lembrete(lembrete_id: int, texto: str | None = None, quando_iso: str | None = None) -> None:
    """Muda o texto e/ou o horário. Horário novo zera os avisos já dados
    (toast, push, banner) — senão um lembrete adiado nunca avisaria de novo."""
    sets, valores = [], []
    if texto is not None:
        sets.append("texto = ?")
        valores.append(texto)
    if quando_iso is not None:
        sets += ["quando = ?", "notificado_desktop = 0", "push_notificado = 0", "confirmado_mobile = 0"]
        valores.append(quando_iso)
    if not sets:
        return
    conn = get_connection()
    conn.execute(f"UPDATE lembretes SET {', '.join(sets)} WHERE id = ?", (*valores, lembrete_id))
    conn.commit()
    conn.close()


def apagar_lembrete(lembrete_id: int) -> None:
    conn = get_connection()
    conn.execute("DELETE FROM lembretes WHERE id = ?", (lembrete_id,))
    conn.commit()
    conn.close()


def init_resumo_diario_db() -> None:
    conn = get_connection()
    conn.execute(
        "CREATE TABLE IF NOT EXISTS resumo_diario (id INTEGER PRIMARY KEY CHECK (id = 1), ultima_data TEXT)"
    )
    conn.commit()
    conn.close()


def resumo_ja_dado_hoje(hoje_iso: str) -> bool:
    """hoje_iso no formato YYYY-MM-DD — usado pelo resumo.py pra só falar
    o resumo do dia uma vez, mesmo reiniciando o widget várias vezes no
    mesmo dia (comum durante desenvolvimento)."""
    init_resumo_diario_db()
    conn = get_connection()
    row = conn.execute("SELECT ultima_data FROM resumo_diario WHERE id = 1").fetchone()
    conn.close()
    return row is not None and row["ultima_data"] == hoje_iso


def marcar_resumo_dado(hoje_iso: str) -> None:
    init_resumo_diario_db()
    conn = get_connection()
    conn.execute(
        "INSERT INTO resumo_diario (id, ultima_data) VALUES (1, ?) "
        "ON CONFLICT(id) DO UPDATE SET ultima_data = excluded.ultima_data",
        (hoje_iso,),
    )
    conn.commit()
    conn.close()


# ── Personalidade (personality.py) — última interação com o Sofos ───────
# Único dado que precisa sobreviver entre processos (widget.py e o
# servidor mobile rodam separados, só compartilham este banco) — o
# histórico de saudações recentes (pra não repetir) fica em memória
# dentro do próprio personality.py, por processo, de propósito: não vale
# a complexidade de coordenar isso entre os dois processos só por causa
# de um efeito cosmético. Mesmo padrão de linha única (id=1) de
# resumo_diario acima — db.py só persiste o que já vem calculado, quem
# decide "agora" é sempre quem chama.

def init_personality_state_db() -> None:
    conn = get_connection()
    conn.execute(
        "CREATE TABLE IF NOT EXISTS personality_state (id INTEGER PRIMARY KEY CHECK (id = 1), ultima_interacao TEXT)"
    )
    conn.commit()
    conn.close()


def obter_ultima_interacao() -> str | None:
    init_personality_state_db()
    conn = get_connection()
    row = conn.execute("SELECT ultima_interacao FROM personality_state WHERE id = 1").fetchone()
    conn.close()
    return row["ultima_interacao"] if row else None


def marcar_interacao_agora(quando_iso: str) -> None:
    init_personality_state_db()
    conn = get_connection()
    conn.execute(
        "INSERT INTO personality_state (id, ultima_interacao) VALUES (1, ?) "
        "ON CONFLICT(id) DO UPDATE SET ultima_interacao = excluded.ultima_interacao",
        (quando_iso,),
    )
    conn.commit()
    conn.close()


# ── Rotina (rotina.py) — expectativas de rotina x gastos reais ──────────
# Três tabelas: rotina_status é o estado real (PENDENTE/CONFIRMADO/
# REGISTRADO/NAO_OCORREU/IGNORADO por data+item, uma linha por dia — nunca
# reabre um status terminal sozinho); rotina_excecoes_permanentes desliga
# um item específico de um dia da semana pra sempre (ex: "toda quarta meu
# pai busca"); rotina_periodos_suspensos suprime TUDO num intervalo de
# datas (férias, sem aula até tal dia). db.py só persiste o que rotina.py
# já decidiu — nenhuma lógica de rotina mora aqui.

def init_rotina_db() -> None:
    conn = get_connection()
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS rotina_status (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            data TEXT NOT NULL,
            item_id TEXT NOT NULL,
            status TEXT NOT NULL,
            criado_em TEXT NOT NULL,
            ultima_pergunta_em TEXT,
            tentativas INTEGER NOT NULL DEFAULT 0,
            resolvido_em TEXT,
            observacao TEXT,
            UNIQUE(data, item_id)
        )
        """
    )
    conn.commit()
    conn.close()


def obter_status_item(data: str, item_id: str) -> dict | None:
    init_rotina_db()
    conn = get_connection()
    row = conn.execute(
        "SELECT * FROM rotina_status WHERE data = ? AND item_id = ?", (data, item_id)
    ).fetchone()
    conn.close()
    return dict(row) if row else None


def listar_status_do_dia(data: str) -> list[dict]:
    init_rotina_db()
    conn = get_connection()
    rows = conn.execute("SELECT * FROM rotina_status WHERE data = ?", (data,)).fetchall()
    conn.close()
    return [dict(row) for row in rows]


def criar_pendencia(data: str, item_id: str, quando_iso: str) -> None:
    init_rotina_db()
    conn = get_connection()
    conn.execute(
        "INSERT INTO rotina_status (data, item_id, status, criado_em) VALUES (?, ?, 'pendente', ?) "
        "ON CONFLICT(data, item_id) DO NOTHING",
        (data, item_id, quando_iso),
    )
    conn.commit()
    conn.close()


def marcar_pergunta_feita(data: str, item_id: str, quando_iso: str) -> None:
    init_rotina_db()
    conn = get_connection()
    conn.execute(
        "UPDATE rotina_status SET ultima_pergunta_em = ?, tentativas = tentativas + 1 "
        "WHERE data = ? AND item_id = ?",
        (quando_iso, data, item_id),
    )
    conn.commit()
    conn.close()


def marcar_status(data: str, item_id: str, status: str, quando_iso: str, observacao: str | None = None) -> None:
    """Se ainda não existir linha pra esse data+item (ex: resolveu direto
    sem passar por criar_pendencia — transação já encontrada na primeira
    checagem), cria na hora com esse status já final."""
    init_rotina_db()
    conn = get_connection()
    conn.execute(
        "INSERT INTO rotina_status (data, item_id, status, criado_em, resolvido_em, observacao) "
        "VALUES (?, ?, ?, ?, ?, ?) "
        "ON CONFLICT(data, item_id) DO UPDATE SET "
        "status = excluded.status, resolvido_em = excluded.resolvido_em, observacao = excluded.observacao",
        (data, item_id, status, quando_iso, quando_iso, observacao),
    )
    conn.commit()
    conn.close()


def init_rotina_excecoes_db() -> None:
    conn = get_connection()
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS rotina_excecoes_permanentes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            weekday INTEGER NOT NULL,
            item_id TEXT NOT NULL,
            criado_em TEXT NOT NULL,
            ativo INTEGER NOT NULL DEFAULT 1,
            UNIQUE(weekday, item_id)
        )
        """
    )
    conn.commit()
    conn.close()


def criar_excecao_permanente(weekday: int, item_id: str, quando_iso: str) -> None:
    init_rotina_excecoes_db()
    conn = get_connection()
    conn.execute(
        "INSERT INTO rotina_excecoes_permanentes (weekday, item_id, criado_em, ativo) VALUES (?, ?, ?, 1) "
        "ON CONFLICT(weekday, item_id) DO UPDATE SET ativo = 1",
        (weekday, item_id, quando_iso),
    )
    conn.commit()
    conn.close()


def excecao_permanente_ativa(weekday: int, item_id: str) -> bool:
    init_rotina_excecoes_db()
    conn = get_connection()
    row = conn.execute(
        "SELECT ativo FROM rotina_excecoes_permanentes WHERE weekday = ? AND item_id = ?",
        (weekday, item_id),
    ).fetchone()
    conn.close()
    return bool(row and row["ativo"])


def init_rotina_periodos_db() -> None:
    conn = get_connection()
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS rotina_periodos_suspensos (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            data_inicio TEXT NOT NULL,
            data_fim TEXT NOT NULL,
            motivo TEXT,
            criado_em TEXT NOT NULL
        )
        """
    )
    conn.commit()
    conn.close()


def criar_periodo_suspenso(data_inicio: str, data_fim: str, motivo: str | None, quando_iso: str) -> None:
    init_rotina_periodos_db()
    conn = get_connection()
    conn.execute(
        "INSERT INTO rotina_periodos_suspensos (data_inicio, data_fim, motivo, criado_em) VALUES (?, ?, ?, ?)",
        (data_inicio, data_fim, motivo, quando_iso),
    )
    conn.commit()
    conn.close()


def esta_em_periodo_suspenso(data_iso: str) -> bool:
    init_rotina_periodos_db()
    conn = get_connection()
    row = conn.execute(
        "SELECT 1 FROM rotina_periodos_suspensos WHERE data_inicio <= ? AND data_fim >= ? LIMIT 1",
        (data_iso, data_iso),
    ).fetchone()
    conn.close()
    return row is not None


# ── Lista de tarefas sem prazo (tarefas_pessoais.py) ─────────────────────
# Diferente de lembretes.py: sem hora nenhuma, só "adiciona/tira da
# lista" — cobre o "lembra que X" que o lembretes.py rejeita de propósito
# por não ter horário (ver eh_pedido_de_lembrete).


def init_tarefas_pessoais_db() -> None:
    conn = get_connection()
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS tarefas_pessoais (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            texto TEXT NOT NULL,
            criado_em TEXT NOT NULL,
            concluida INTEGER NOT NULL DEFAULT 0
        )
        """
    )
    conn.commit()
    conn.close()


def adicionar_tarefa(texto: str) -> int:
    init_tarefas_pessoais_db()
    conn = get_connection()
    cursor = conn.execute(
        "INSERT INTO tarefas_pessoais (texto, criado_em) VALUES (?, ?)",
        (texto, _now()),
    )
    conn.commit()
    novo_id = cursor.lastrowid
    conn.close()
    return novo_id


def listar_tarefas_pendentes(limite: int = 50) -> list[dict]:
    init_tarefas_pessoais_db()
    conn = get_connection()
    rows = conn.execute(
        "SELECT id, texto FROM tarefas_pessoais WHERE concluida = 0 ORDER BY id ASC LIMIT ?",
        (limite,),
    ).fetchall()
    conn.close()
    return [dict(row) for row in rows]


def concluir_tarefa(tarefa_id: int) -> None:
    conn = get_connection()
    conn.execute("UPDATE tarefas_pessoais SET concluida = 1 WHERE id = ?", (tarefa_id,))
    conn.commit()
    conn.close()


# ── Permission Manager (permissions.py) ──────────────────────────────────
# `permissoes_overrides` guarda só as ações que o Pedro mexeu manualmente
# (liberar_acao/bloquear_acao/resetar_acao) — a maioria das ações usa o
# nível padrão da taxonomia em permissions.py e nunca aparece aqui.
# `permissoes_log` é o histórico de toda decisão tomada (permitido/precisa
# confirmação/negado), pra auditoria — nunca apaga sozinho.

def init_permissoes_db() -> None:
    conn = get_connection()
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS permissoes_overrides (
            acao TEXT PRIMARY KEY,
            nivel TEXT NOT NULL,
            atualizado_em TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS permissoes_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            acao TEXT NOT NULL,
            decisao TEXT NOT NULL,
            detalhe TEXT NOT NULL DEFAULT '',
            quando TEXT NOT NULL
        )
        """
    )
    conn.commit()
    conn.close()


def obter_override_permissao(acao: str) -> str | None:
    init_permissoes_db()
    conn = get_connection()
    row = conn.execute("SELECT nivel FROM permissoes_overrides WHERE acao = ?", (acao,)).fetchone()
    conn.close()
    return row["nivel"] if row else None


def definir_override_permissao(acao: str, nivel: str) -> None:
    init_permissoes_db()
    conn = get_connection()
    conn.execute(
        "INSERT INTO permissoes_overrides (acao, nivel, atualizado_em) VALUES (?, ?, ?) "
        "ON CONFLICT(acao) DO UPDATE SET nivel = excluded.nivel, atualizado_em = excluded.atualizado_em",
        (acao, nivel, _now()),
    )
    conn.commit()
    conn.close()


def remover_override_permissao(acao: str) -> None:
    conn = get_connection()
    conn.execute("DELETE FROM permissoes_overrides WHERE acao = ?", (acao,))
    conn.commit()
    conn.close()


def listar_overrides_permissao() -> list[dict]:
    init_permissoes_db()
    conn = get_connection()
    rows = conn.execute("SELECT acao, nivel, atualizado_em FROM permissoes_overrides ORDER BY acao ASC").fetchall()
    conn.close()
    return [dict(row) for row in rows]


def registrar_log_permissao(acao: str, decisao: str, detalhe: str = "") -> None:
    init_permissoes_db()
    conn = get_connection()
    conn.execute(
        "INSERT INTO permissoes_log (acao, decisao, detalhe, quando) VALUES (?, ?, ?, ?)",
        (acao, decisao, detalhe, _now()),
    )
    conn.commit()
    conn.close()


def listar_log_permissoes(limite: int = 50) -> list[dict]:
    init_permissoes_db()
    conn = get_connection()
    rows = conn.execute(
        "SELECT acao, decisao, detalhe, quando FROM permissoes_log ORDER BY id DESC LIMIT ?",
        (limite,),
    ).fetchall()
    conn.close()
    return [dict(row) for row in rows]


# ── Task Manager (tasks.py) — Task Store ─────────────────────────────────
# Diferente de `lembretes` (aviso simples com horário) e `tarefas_pessoais`
# (lista sem prazo): aqui é tarefa COM prazo, com recorrência de verdade e
# um campo `actions` já pensado pro futuro (hoje só "notification" roda de
# verdade — ver tasks.py). `due_at` é sempre a PRÓXIMA execução (pra
# recorrente, é reescrito a cada disparo); `recurrence` é o padrão fixo
# (JSON) que gera o próximo `due_at`, nunca muda depois de criada.
#
# status: pending (nunca disparou) → running (disparando agora) →
#   completed (tarefa única, terminou) OU scheduled (recorrente, voltou a
#   esperar a próxima ocorrência) OU failed (deu erro) — cancelled a
#   qualquer momento antes de completed/failed.

def init_tasks_db() -> None:
    conn = get_connection()
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS tasks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            description TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'pending',
            priority TEXT NOT NULL DEFAULT 'normal',
            created_at TEXT NOT NULL,
            due_at TEXT NOT NULL,
            recurrence TEXT,
            next_run TEXT,
            completed_at TEXT,
            last_error TEXT,
            source TEXT NOT NULL DEFAULT 'chat',
            actions TEXT NOT NULL DEFAULT '["notification"]'
        )
        """
    )
    # ADD COLUMN em cima de CREATE TABLE IF NOT EXISTS, mesmo padrão do
    # push_notificado em lembretes: quem já tinha `tasks` antes do gatilho
    # por evento existir ("quando eu chegar em casa...") não pode ficar com
    # o banco desatualizado. trigger_type distingue tarefa por HORÁRIO
    # (padrão, devorada por tasks_vencidas) de tarefa por EVENTO (due_at
    # aqui vira só "não antes de", quem dispara de verdade é o usuário
    # dizendo "cheguei"/"saí" — ver tasks_aguardando_evento). trigger_data
    # guarda {"evento": "chegada"|"saida", "local": ..., "recorrente": bool}
    # como JSON pras tarefas por evento.
    try:
        conn.execute("ALTER TABLE tasks ADD COLUMN trigger_type TEXT NOT NULL DEFAULT 'time'")
    except sqlite3.OperationalError:
        pass  # coluna já existe
    try:
        conn.execute("ALTER TABLE tasks ADD COLUMN trigger_data TEXT")
    except sqlite3.OperationalError:
        pass  # coluna já existe
    conn.commit()
    conn.close()


def criar_task(
    title: str,
    due_at: str,
    description: str = "",
    recurrence: str | None = None,
    priority: str = "normal",
    source: str = "chat",
    actions: str = '["notification"]',
    trigger_type: str = "time",
    trigger_data: str | None = None,
) -> int:
    init_tasks_db()
    conn = get_connection()
    cursor = conn.execute(
        "INSERT INTO tasks (title, description, status, priority, created_at, due_at, recurrence, source, actions, trigger_type, trigger_data) "
        "VALUES (?, ?, 'pending', ?, ?, ?, ?, ?, ?, ?, ?)",
        (title, description, priority, _now(), due_at, recurrence, source, actions, trigger_type, trigger_data),
    )
    conn.commit()
    novo_id = cursor.lastrowid
    conn.close()
    return novo_id


def obter_task(task_id: int) -> dict | None:
    init_tasks_db()
    conn = get_connection()
    row = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
    conn.close()
    return dict(row) if row else None


def listar_tasks(status: str | None = None, limite: int = 100) -> list[dict]:
    init_tasks_db()
    conn = get_connection()
    if status:
        rows = conn.execute(
            "SELECT * FROM tasks WHERE status = ? ORDER BY due_at ASC LIMIT ?", (status, limite)
        ).fetchall()
    else:
        rows = conn.execute("SELECT * FROM tasks ORDER BY due_at ASC LIMIT ?", (limite,)).fetchall()
    conn.close()
    return [dict(row) for row in rows]


def listar_tasks_ativas(limite: int = 50) -> list[dict]:
    """pending ou scheduled — o que ainda vai disparar, únicas ou
    recorrentes, ordenado pela próxima execução."""
    init_tasks_db()
    conn = get_connection()
    rows = conn.execute(
        "SELECT * FROM tasks WHERE status IN ('pending', 'scheduled') ORDER BY due_at ASC LIMIT ?",
        (limite,),
    ).fetchall()
    conn.close()
    return [dict(row) for row in rows]


def tasks_vencidas(agora_iso: str) -> list[dict]:
    """pending/scheduled POR HORÁRIO cujo due_at já passou — é isso que o
    scheduler (tasks.checar_tasks_e_executar) dispara a cada checagem.
    trigger_type='event' fica de fora de propósito: essas só disparam
    quando o usuário diz "cheguei"/"saí" (ver tasks_aguardando_evento),
    nunca por polling de due_at."""
    init_tasks_db()
    conn = get_connection()
    rows = conn.execute(
        "SELECT * FROM tasks WHERE status IN ('pending', 'scheduled') AND trigger_type = 'time' AND due_at <= ? "
        "ORDER BY due_at ASC",
        (agora_iso,),
    ).fetchall()
    conn.close()
    return [dict(row) for row in rows]


def tasks_aguardando_evento(agora_iso: str) -> list[dict]:
    """pending/scheduled POR EVENTO cujo due_at ("não antes de") já
    chegou — candidatas a disparar quando o usuário disser "cheguei"/
    "saí". Filtro fino por evento/local é feito em Python (tasks.py), não
    aqui em SQL, pra não depender da extensão JSON1 do SQLite."""
    init_tasks_db()
    conn = get_connection()
    rows = conn.execute(
        "SELECT * FROM tasks WHERE status IN ('pending', 'scheduled') AND trigger_type = 'event' AND due_at <= ? "
        "ORDER BY due_at ASC",
        (agora_iso,),
    ).fetchall()
    conn.close()
    return [dict(row) for row in rows]


def marcar_task_executando(task_id: int) -> None:
    conn = get_connection()
    conn.execute("UPDATE tasks SET status = 'running' WHERE id = ?", (task_id,))
    conn.commit()
    conn.close()


def marcar_task_concluida(task_id: int, completed_at_iso: str) -> None:
    conn = get_connection()
    conn.execute(
        "UPDATE tasks SET status = 'completed', completed_at = ?, last_error = NULL WHERE id = ?",
        (completed_at_iso, task_id),
    )
    conn.commit()
    conn.close()


def marcar_task_agendada_de_novo(task_id: int, novo_due_at_iso: str) -> None:
    """Tarefa recorrente que acabou de disparar — volta a esperar,
    apontando due_at pra próxima ocorrência (recurrence continua o mesmo,
    é só o padrão fixo; due_at é sempre a próxima data concreta)."""
    conn = get_connection()
    conn.execute(
        "UPDATE tasks SET status = 'scheduled', due_at = ?, next_run = ?, last_error = NULL WHERE id = ?",
        (novo_due_at_iso, novo_due_at_iso, task_id),
    )
    conn.commit()
    conn.close()


def marcar_task_falhou(task_id: int, erro: str) -> None:
    conn = get_connection()
    conn.execute("UPDATE tasks SET status = 'failed', last_error = ? WHERE id = ?", (erro, task_id))
    conn.commit()
    conn.close()


def cancelar_task(task_id: int) -> None:
    conn = get_connection()
    conn.execute("UPDATE tasks SET status = 'cancelled' WHERE id = ?", (task_id,))
    conn.commit()
    conn.close()


def atualizar_task(task_id: int, **campos) -> None:
    """Atualização parcial — só usado pra editar título/prazo/prioridade/
    descrição de uma tarefa que ainda não rodou (ver tasks.editar_task).
    Campos desconhecidos são ignorados (proteção simples contra passar uma
    coluna que não existe por engano)."""
    colunas_validas = {"title", "description", "due_at", "priority"}
    campos = {k: v for k, v in campos.items() if k in colunas_validas}
    if not campos:
        return
    init_tasks_db()
    conn = get_connection()
    set_clause = ", ".join(f"{coluna} = ?" for coluna in campos)
    conn.execute(f"UPDATE tasks SET {set_clause} WHERE id = ?", (*campos.values(), task_id))
    conn.commit()
    conn.close()


# ── Context Manager (context_manager.py) — memória operacional ──────────
# Diferente de tudo acima (messages/memories/lembretes/tasks...): isto não
# é dado permanente do usuário, é o que está relevante AGORA na interação
# — último arquivo/pasta/tarefa/busca relevante — pra resolver "abre ele"
# sem o modelo precisar adivinhar um recurso (ver reference_resolver.py).
# Compartilhada entre widget.py e o servidor mobile pelo mesmo sofos.db
# (mesmo get_connection de sempre). `context_key` é o SLOT (primary/file/
# folder/task/search/result); `resource_type` é o tipo real do recurso
# guardado nesse slot (ex: o slot "primary" pode ter resource_type "file"
# ou "task", dependendo do que foi relevante por último). Uma linha por
# (session_id, context_key) — cada set substitui a anterior do mesmo
# slot, nunca acumula histórico de conversa.

def init_session_context_db() -> None:
    conn = get_connection()
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS session_context (
            session_id TEXT NOT NULL,
            context_key TEXT NOT NULL,
            resource_type TEXT NOT NULL,
            resource_id TEXT NOT NULL,
            data TEXT NOT NULL DEFAULT '{}',
            updated_at TEXT NOT NULL,
            PRIMARY KEY (session_id, context_key)
        )
        """
    )
    conn.commit()
    conn.close()


def set_session_context(
    session_id: str, context_key: str, resource_type: str, resource_id: str, data_json: str
) -> None:
    init_session_context_db()
    conn = get_connection()
    conn.execute(
        "INSERT INTO session_context (session_id, context_key, resource_type, resource_id, data, updated_at) "
        "VALUES (?, ?, ?, ?, ?, ?) "
        "ON CONFLICT(session_id, context_key) DO UPDATE SET "
        "resource_type = excluded.resource_type, resource_id = excluded.resource_id, "
        "data = excluded.data, updated_at = excluded.updated_at",
        (session_id, context_key, resource_type, resource_id, data_json, _now()),
    )
    conn.commit()
    conn.close()


def get_session_context(session_id: str, context_key: str) -> dict | None:
    init_session_context_db()
    conn = get_connection()
    row = conn.execute(
        "SELECT context_key, resource_type, resource_id, data, updated_at FROM session_context "
        "WHERE session_id = ? AND context_key = ?",
        (session_id, context_key),
    ).fetchone()
    conn.close()
    return dict(row) if row else None


# ── Integração Spotify (spotify.py) ──────────────────────────────────────
# Única conta (o próprio Pedro) — mesma linha id=1 sempre, mesmo padrão de
# resumo_diario/personality_state acima. `spotify_oauth_pendente` guarda o
# code_verifier (PKCE) entre o /spotify/login e o /spotify/callback — sem
# isso não daria pra completar a troca de token, já que o verifier nunca
# vai pro Spotify, só o code_challenge derivado dele.

def init_spotify_db() -> None:
    conn = get_connection()
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS spotify_account (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            spotify_user_id TEXT NOT NULL,
            access_token TEXT NOT NULL,
            refresh_token TEXT NOT NULL,
            expires_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS spotify_oauth_pendente (
            state TEXT PRIMARY KEY,
            code_verifier TEXT NOT NULL,
            criado_em TEXT NOT NULL
        )
        """
    )
    conn.commit()
    conn.close()


def salvar_tokens_spotify(spotify_user_id: str, access_token: str, refresh_token: str, expires_at_iso: str) -> None:
    init_spotify_db()
    conn = get_connection()
    conn.execute(
        "INSERT INTO spotify_account (id, spotify_user_id, access_token, refresh_token, expires_at, updated_at) "
        "VALUES (1, ?, ?, ?, ?, ?) "
        "ON CONFLICT(id) DO UPDATE SET spotify_user_id = excluded.spotify_user_id, "
        "access_token = excluded.access_token, refresh_token = excluded.refresh_token, "
        "expires_at = excluded.expires_at, updated_at = excluded.updated_at",
        (spotify_user_id, access_token, refresh_token, expires_at_iso, _now()),
    )
    conn.commit()
    conn.close()


def obter_tokens_spotify() -> dict | None:
    init_spotify_db()
    conn = get_connection()
    row = conn.execute("SELECT * FROM spotify_account WHERE id = 1").fetchone()
    conn.close()
    return dict(row) if row else None


def desconectar_spotify() -> None:
    init_spotify_db()
    conn = get_connection()
    conn.execute("DELETE FROM spotify_account WHERE id = 1")
    conn.commit()
    conn.close()


def salvar_oauth_pendente_spotify(state: str, code_verifier: str) -> None:
    init_spotify_db()
    conn = get_connection()
    # Limpa pendências velhas (>10min, login abandonado no meio) antes de
    # inserir a nova, pra a tabela não crescer sozinha pra sempre.
    limite = (datetime.now(timezone.utc) - timedelta(minutes=10)).isoformat()
    conn.execute("DELETE FROM spotify_oauth_pendente WHERE criado_em < ?", (limite,))
    conn.execute(
        "INSERT INTO spotify_oauth_pendente (state, code_verifier, criado_em) VALUES (?, ?, ?)",
        (state, code_verifier, _now()),
    )
    conn.commit()
    conn.close()


def consumir_oauth_pendente_spotify(state: str) -> str | None:
    """Lê e apaga na mesma chamada — um state só pode ser trocado uma vez
    (proteção contra reuso/replay do callback)."""
    init_spotify_db()
    conn = get_connection()
    row = conn.execute(
        "SELECT code_verifier FROM spotify_oauth_pendente WHERE state = ?", (state,)
    ).fetchone()
    if row:
        conn.execute("DELETE FROM spotify_oauth_pendente WHERE state = ?", (state,))
        conn.commit()
    conn.close()
    return row["code_verifier"] if row else None


def clear_session_context(session_id: str, context_key: str | None = None) -> None:
    """context_key=None limpa TODOS os slots dessa sessão de uma vez
    (equivalente a "esqueça o contexto atual") — usado por clear_context;
    um context_key específico limpa só aquele slot (clear_type)."""
    init_session_context_db()
    conn = get_connection()
    if context_key is None:
        conn.execute("DELETE FROM session_context WHERE session_id = ?", (session_id,))
    else:
        conn.execute(
            "DELETE FROM session_context WHERE session_id = ? AND context_key = ?", (session_id, context_key)
        )
    conn.commit()
    conn.close()
