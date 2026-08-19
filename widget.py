# ============================================================
#  WIDGET.PY — Janela Flutuante do Sofos (versão completa)
#
#  Funcionalidades:
#  - 📨 Enviar   → manda texto para o Sofos responder
#  - 🔍 Ver Tela → captura a tela e descreve em português
#  - 🎤 Voz      → você fala, o Sofos ouve e responde em voz
#  - 👆 Clicar   → você diz o que clicar, ele clica
#  - 🔧 Código   → Sofos modifica o próprio código
#  - 🗑 Limpar   → apaga o histórico
#
#  O orquestrador analisa o que você escreveu/falou e decide
#  automaticamente qual módulo usar.
# ============================================================

import os
import threading
import tkinter as tk
from tkinter import scrolledtext

import ollama
from dotenv import load_dotenv

import vision
import clique
import agente

load_dotenv()

# ── Configurações ─────────────────────────────────────────

OLLAMA_HOST  = os.getenv("OLLAMA_HOST", "http://127.0.0.1:11434")
MODELO_TEXTO = os.getenv("OLLAMA_MODEL", "qwen2.5:7b")

# Voz ativada por padrão? Pode desligar pra resposta só em texto
VOZ_ATIVADA = os.getenv("SOFOS_VOZ", "true").lower() == "true"

# ── Cores e fontes ─────────────────────────────────────────

COR_FUNDO       = "#0d1117"
COR_TEXTO       = "#e6edf3"
COR_BOTAO       = "#21262d"
COR_BOTAO_HOVER = "#30363d"
COR_DESTAQUE    = "#58a6ff"
COR_ENTRADA     = "#161b22"
COR_ERRO        = "#f85149"
COR_AVISO       = "#d29922"
COR_SUCESSO     = "#3fb950"

FONTE_NORMAL  = ("Consolas", 10)
FONTE_TITULO  = ("Consolas", 11, "bold")
FONTE_PEQUENA = ("Consolas", 8)

TRANSPARENCIA  = 0.92
LARGURA_JANELA = 440
ALTURA_JANELA  = 560


# ── Janela flutuante ──────────────────────────────────────

class JanelaFlutuante:

    def __init__(self, raiz: tk.Tk):
        self.raiz = raiz
        self._codigo_pendente = None   # código gerado aguardando confirmação
        self._arquivo_pendente = None  # arquivo que será modificado
        self._x_inicio = 0
        self._y_inicio = 0
        self._configurar_janela()
        self._montar_interface()

    # ── Configuração da janela ─────────────────────────────

    def _configurar_janela(self):
        self.raiz.overrideredirect(True)           # sem borda
        self.raiz.attributes("-topmost", True)     # sempre por cima
        self.raiz.attributes("-alpha", TRANSPARENCIA)
        self.raiz.configure(bg=COR_FUNDO)
        largura_tela = self.raiz.winfo_screenwidth()
        pos_x = largura_tela - LARGURA_JANELA - 30
        self.raiz.geometry(f"{LARGURA_JANELA}x{ALTURA_JANELA}+{pos_x}+30")

    # ── Interface gráfica ──────────────────────────────────

    def _montar_interface(self):
        # Barra de título (também usada para arrastar)
        self.barra = tk.Frame(self.raiz, bg=COR_DESTAQUE, height=32, cursor="fleur")
        self.barra.pack(fill="x")
        self.barra.pack_propagate(False)

        tk.Label(
            self.barra, text="  🤖  SOFOS",
            bg=COR_DESTAQUE, fg=COR_FUNDO, font=FONTE_TITULO,
        ).pack(side="left", pady=5)

        # Botão de fechar
        btn_x = tk.Label(
            self.barra, text="  ×  ",
            bg=COR_DESTAQUE, fg=COR_FUNDO,
            font=("Consolas", 14, "bold"), cursor="hand2",
        )
        btn_x.pack(side="right")
        btn_x.bind("<Button-1>", lambda e: self.raiz.destroy())

        # Ativa arrastar ao clicar na barra
        self.barra.bind("<ButtonPress-1>", self._iniciar_arraste)
        self.barra.bind("<B1-Motion>",     self._mover_janela)

        # Área de saída (respostas)
        frame_saida = tk.Frame(self.raiz, bg=COR_FUNDO, padx=8, pady=8)
        frame_saida.pack(fill="both", expand=True)

        self.saida = scrolledtext.ScrolledText(
            frame_saida,
            bg=COR_ENTRADA, fg=COR_TEXTO, font=FONTE_NORMAL,
            wrap=tk.WORD, state="disabled", relief="flat", bd=0,
            padx=8, pady=8, insertbackground=COR_DESTAQUE,
        )
        self.saida.pack(fill="both", expand=True)

        # Estilos de texto
        self.saida.tag_config("destaque", foreground=COR_DESTAQUE)
        self.saida.tag_config("erro",     foreground=COR_ERRO)
        self.saida.tag_config("sistema",  foreground="#8b949e")
        self.saida.tag_config("aviso",    foreground=COR_AVISO)
        self.saida.tag_config("sucesso",  foreground=COR_SUCESSO)
        self.saida.tag_config("codigo",   foreground="#79c0ff", font=("Consolas", 9))

        # Separador
        tk.Frame(self.raiz, bg=COR_BOTAO, height=1).pack(fill="x")

        # Campo de entrada
        frame_entrada = tk.Frame(self.raiz, bg=COR_FUNDO, padx=8, pady=6)
        frame_entrada.pack(fill="x")

        self.entrada = tk.Entry(
            frame_entrada,
            bg=COR_ENTRADA, fg=COR_TEXTO, font=FONTE_NORMAL,
            relief="flat", bd=4, insertbackground=COR_DESTAQUE,
        )
        self.entrada.pack(fill="x", ipady=4)
        self.entrada.bind("<Return>", lambda e: self._processar_entrada())
        self._set_placeholder("Digite ou fale um comando...")

        # Fila de botões — linha 1
        frame_b1 = tk.Frame(self.raiz, bg=COR_FUNDO, padx=8, pady=3)
        frame_b1.pack(fill="x")

        self.btn_enviar = self._criar_botao(frame_b1, "📨 Enviar",   self._processar_entrada)
        self.btn_tela   = self._criar_botao(frame_b1, "🔍 Ver Tela", self._ver_tela)
        self.btn_voz    = self._criar_botao(frame_b1, "🎤 Voz",      self._ouvir_e_processar)

        self.btn_enviar.pack(side="left", padx=(0, 4))
        self.btn_tela.pack(side="left",   padx=(0, 4))
        self.btn_voz.pack(side="left",    padx=(0, 4))

        # Fila de botões — linha 2
        frame_b2 = tk.Frame(self.raiz, bg=COR_FUNDO, padx=8, pady=3)
        frame_b2.pack(fill="x")

        self.btn_limpar = self._criar_botao(frame_b2, "🗑 Limpar", self._limpar)
        self.btn_limpar.pack(side="right")

        self._todos_botoes = [self.btn_enviar, self.btn_tela, self.btn_voz, self.btn_limpar]

        # Barra de status
        self.status = tk.Label(
            self.raiz, text="Pronto.",
            bg=COR_FUNDO, fg="#8b949e", font=FONTE_PEQUENA, anchor="w", padx=10,
        )
        self.status.pack(fill="x", pady=(0, 4))

        # Boas-vindas
        self._mostrar("sistema", "Sofos iniciado. Olá! 👋\n")
        self._mostrar("sistema", f"Modelo: {MODELO_TEXTO}\n")
        self._mostrar("sistema", f"Voz: {'ativada 🔊' if VOZ_ATIVADA else 'desativada 🔇'}\n")
        self._mostrar("sistema", "─" * 45 + "\n\n")
        self._mostrar("sistema", "Comandos disponíveis:\n")
        self._mostrar("sistema", "  • Perguntas → resposta em texto e voz\n")
        self._mostrar("sistema", "  • 'clica em X' → clica na tela\n")
        self._mostrar("sistema", "  • 'adiciona X no widget' → modifica o código\n")
        self._mostrar("sistema", "─" * 45 + "\n\n")

    # ── Arrastar janela ────────────────────────────────────

    def _iniciar_arraste(self, evento):
        self._x_inicio = evento.x
        self._y_inicio = evento.y

    def _mover_janela(self, evento):
        x = self.raiz.winfo_pointerx() - self._x_inicio
        y = self.raiz.winfo_pointery() - self._y_inicio
        self.raiz.geometry(f"+{x}+{y}")

    # ── Criação de botões ──────────────────────────────────

    def _criar_botao(self, pai, texto, comando):
        btn = tk.Button(
            pai, text=texto, command=comando,
            bg=COR_BOTAO, fg=COR_TEXTO, font=FONTE_PEQUENA,
            relief="flat", bd=0, padx=10, pady=5,
            cursor="hand2", activebackground=COR_BOTAO_HOVER,
            activeforeground=COR_TEXTO,
        )
        btn.bind("<Enter>", lambda e: btn.configure(bg=COR_BOTAO_HOVER))
        btn.bind("<Leave>", lambda e: btn.configure(bg=COR_BOTAO))
        return btn

    # ── Placeholder ────────────────────────────────────────

    def _set_placeholder(self, texto):
        self.entrada.insert(0, texto)
        self.entrada.configure(fg="#8b949e")

        def _ao_focar(evento):
            if self.entrada.get() == texto:
                self.entrada.delete(0, "end")
                self.entrada.configure(fg=COR_TEXTO)

        def _ao_desfocar(evento):
            if not self.entrada.get():
                self.entrada.insert(0, texto)
                self.entrada.configure(fg="#8b949e")

        self.entrada.bind("<FocusIn>",  _ao_focar)
        self.entrada.bind("<FocusOut>", _ao_desfocar)

    # ── Orquestrador principal ─────────────────────────────

    def _processar_texto(self, texto: str):
        """
        Recebe um texto (digitado ou transcrito por voz) e decide
        qual módulo usar:

        1. Se for confirmação de código pendente → aplica a modificação
        2. Se for comando de clique → clique.clicar_em()
        3. Se for pedido de modificação de código → agente.gerar_modificacao()
        4. Caso contrário → Ollama (resposta de texto/voz)
        """
        if not texto or texto == "Digite ou fale um comando...":
            return

        self._mostrar("destaque", f"Você: {texto}\n")

        # ── Caso 1: Confirmação de código pendente ─────────
        if self._codigo_pendente:
            texto_lower = texto.lower().strip()

            if texto_lower in ["sim", "s", "yes", "y", "confirma", "aplica", "ok"]:
                threading.Thread(
                    target=self._aplicar_codigo_pendente,
                    daemon=True,
                ).start()
                return

            if texto_lower in ["não", "nao", "n", "no", "cancela", "cancelar"]:
                self._codigo_pendente = None
                self._arquivo_pendente = None
                self._mostrar("aviso", "Sofos: Modificação cancelada.\n\n")
                self._atualizar_status("Pronto.")
                return

        # ── Caso 2: Comando de clique ──────────────────────
        alvo_clique = clique.detectar_comando_clique(texto)
        if alvo_clique:
            threading.Thread(
                target=self._executar_clique,
                args=(alvo_clique,),
                daemon=True,
            ).start()
            return

        # ── Caso 3: Modificação de código ─────────────────
        eh_mod, instrucao, arquivo = agente.detectar_comando_modificacao(texto)
        if eh_mod:
            threading.Thread(
                target=self._gerar_modificacao,
                args=(instrucao, arquivo),
                daemon=True,
            ).start()
            return

        # ── Caso 4: Pergunta normal para o Ollama ─────────
        threading.Thread(
            target=self._chamar_ollama_texto,
            args=(texto,),
            daemon=True,
        ).start()

    def _processar_entrada(self):
        """Chamado quando o usuário clica em Enviar ou pressiona Enter."""
        texto = self.entrada.get().strip()
        self.entrada.delete(0, "end")
        self._processar_texto(texto)

    # ── Ações dos botões ───────────────────────────────────

    def _ver_tela(self):
        """Captura a tela e descreve em português."""
        self._mostrar("destaque", "Você: [capturando tela...]\n")
        threading.Thread(target=self._chamar_ollama_visao, daemon=True).start()

    def _ouvir_e_processar(self):
        """Grava o microfone, transcreve e processa o comando."""
        threading.Thread(target=self._fluxo_voz, daemon=True).start()

    def _limpar(self):
        self.saida.configure(state="normal")
        self.saida.delete("1.0", "end")
        self.saida.configure(state="disabled")
        self._atualizar_status("Histórico limpo.")

    # ── Chamadas aos módulos (em threads) ──────────────────

    def _fluxo_voz(self):
        """Ouve o microfone e processa o que foi dito."""
        self._atualizar_status("🎤 Ouvindo... (fale agora!)")
        self._desabilitar_botoes()

        try:
            import voz
            texto = voz.ouvir()

            if not texto:
                self._mostrar("aviso", "Sofos: Não entendi. Tente novamente.\n\n")
                self._atualizar_status("Pronto.")
                return

            # Mostra o que foi ouvido na tela
            self._mostrar("destaque", f"Você (voz): {texto}\n")

            # Processa o texto normalmente
            self._processar_texto_interno(texto)

        except ImportError:
            self._mostrar("erro", "Erro: instale faster-whisper e sounddevice\n\n")
        except Exception as e:
            self._mostrar("erro", f"Erro de voz: {e}\n\n")
            print(f"Erro voz: {e}")
        finally:
            self._habilitar_botoes()

    def _processar_texto_interno(self, texto: str):
        """
        Versão interna do processador de texto — não desabilita botões
        (pois já foram desabilitados pelo fluxo de voz).
        """
        alvo_clique = clique.detectar_comando_clique(texto)
        if alvo_clique:
            self._executar_clique(alvo_clique)
            return

        eh_mod, instrucao, arquivo = agente.detectar_comando_modificacao(texto)
        if eh_mod:
            self._gerar_modificacao(instrucao, arquivo)
            return

        self._chamar_ollama_texto(texto)

    def _chamar_ollama_texto(self, pergunta: str):
        """Envia pergunta ao Ollama e exibe + fala a resposta."""
        self._atualizar_status("Pensando...")
        self._desabilitar_botoes()

        try:
            cliente = ollama.Client(host=OLLAMA_HOST)
            resposta = cliente.chat(
                model=MODELO_TEXTO,
                messages=[{"role": "user", "content": pergunta}],
            )
            texto = resposta["message"]["content"]
            self._mostrar("normal", f"Sofos: {texto}\n\n")
            self._atualizar_status("Pronto.")

            if VOZ_ATIVADA:
                import voz
                voz.falar(texto)

        except Exception as e:
            self._mostrar("erro", f"Erro: {e}\n\n")
            self._atualizar_status("Erro ao conectar com o Ollama.")
        finally:
            self._habilitar_botoes()

    def _chamar_ollama_visao(self):
        """Captura a tela, descreve em inglês e traduz para português."""
        self._atualizar_status("Capturando tela...")
        self._desabilitar_botoes()

        try:
            # moondream descreve em inglês
            descricao_en = vision.perguntar_sobre_tela(
                "Describe everything you see on the screen in detail. "
                "What apps are open? What text is visible? "
                "What is the main content on screen?"
            )

            # qwen2.5 traduz para português
            self._atualizar_status("Traduzindo...")
            cliente = ollama.Client(host=OLLAMA_HOST)
            traducao = cliente.chat(
                model=MODELO_TEXTO,
                messages=[{
                    "role": "user",
                    "content": (
                        "Traduza para português brasileiro de forma natural, "
                        f"sem adicionar nada além da tradução: {descricao_en}"
                    )
                }]
            )
            resposta_pt = traducao["message"]["content"]

            self._mostrar("normal", f"Sofos (visão): {resposta_pt}\n\n")
            self._atualizar_status("Pronto.")

            if VOZ_ATIVADA:
                import voz
                voz.falar(resposta_pt)

        except Exception as e:
            self._mostrar("erro", f"Erro de visão: {e}\n\n")
            self._atualizar_status("Erro na captura de tela.")
        finally:
            self._habilitar_botoes()

    def _executar_clique(self, alvo: str):
        """Localiza o elemento na tela e clica nele."""
        self._atualizar_status(f"Procurando '{alvo}' na tela...")
        self._desabilitar_botoes()

        try:
            resultado = clique.clicar_em(alvo)
            self._mostrar("sucesso", f"Sofos: {resultado}\n\n")
            self._atualizar_status("Pronto.")

            if VOZ_ATIVADA:
                import voz
                voz.falar(resultado)

        except Exception as e:
            self._mostrar("erro", f"Erro ao clicar: {e}\n\n")
            self._atualizar_status("Erro no clique.")
        finally:
            self._habilitar_botoes()

    def _gerar_modificacao(self, instrucao: str, arquivo: str):
        """
        Gera uma modificação de código e pede confirmação antes de aplicar.
        O código fica em self._codigo_pendente até o usuário confirmar.
        """
        self._atualizar_status("Gerando modificação de código...")
        self._desabilitar_botoes()

        try:
            codigo_novo = agente.gerar_modificacao(instrucao, arquivo)

            # Guarda o código gerado aguardando confirmação
            self._codigo_pendente = codigo_novo
            self._arquivo_pendente = arquivo

            # Mostra preview (primeiras 30 linhas)
            preview = "\n".join(codigo_novo.split("\n")[:30])
            self._mostrar("aviso", f"\n⚠️ Sofos quer modificar '{arquivo}'.\n")
            self._mostrar("aviso", "Preview (primeiras 30 linhas):\n")
            self._mostrar("codigo", preview + "\n...\n\n")
            self._mostrar("aviso", "Digite 'sim' para aplicar ou 'não' para cancelar.\n\n")
            self._atualizar_status("Aguardando confirmação...")

        except Exception as e:
            self._mostrar("erro", f"Erro ao gerar modificação: {e}\n\n")
            self._atualizar_status("Erro.")
        finally:
            self._habilitar_botoes()

    def _aplicar_codigo_pendente(self):
        """Aplica o código que está aguardando confirmação."""
        self._atualizar_status("Aplicando modificação...")
        self._desabilitar_botoes()

        try:
            backup = agente.aplicar_modificacao(self._arquivo_pendente, self._codigo_pendente)
            self._mostrar("sucesso", f"✓ '{self._arquivo_pendente}' atualizado!\n")
            self._mostrar("sistema", f"Backup salvo em: {os.path.basename(backup)}\n")
            self._mostrar("sistema", "Reinicie o widget para ver as mudanças: python widget.py\n\n")
            self._atualizar_status("Modificação aplicada!")

            if VOZ_ATIVADA:
                import voz
                voz.falar("Código atualizado com sucesso! Reinicie o widget para ver as mudanças.")

        except Exception as e:
            self._mostrar("erro", f"Erro ao aplicar: {e}\n\n")
        finally:
            self._codigo_pendente = None
            self._arquivo_pendente = None
            self._habilitar_botoes()

    # ── Utilitários ────────────────────────────────────────

    def _mostrar(self, estilo: str, texto: str):
        """Adiciona texto na área de saída com estilo de cor."""
        self.raiz.after(0, self._mostrar_ts, estilo, texto)

    def _mostrar_ts(self, estilo: str, texto: str):
        """Thread-safe: roda na thread principal do tkinter."""
        self.saida.configure(state="normal")
        self.saida.insert("end", texto, estilo)
        self.saida.see("end")
        self.saida.configure(state="disabled")

    def _atualizar_status(self, texto: str):
        self.raiz.after(0, self.status.configure, {"text": texto})

    def _desabilitar_botoes(self):
        self.raiz.after(0, self._toggle_botoes, False)

    def _habilitar_botoes(self):
        self.raiz.after(0, self._toggle_botoes, True)

    def _toggle_botoes(self, habilitado: bool):
        estado = "normal" if habilitado else "disabled"
        for btn in self._todos_botoes:
            btn.configure(state=estado)


# ── Ponto de entrada ──────────────────────────────────────

def iniciar():
    raiz = tk.Tk()
    JanelaFlutuante(raiz)
    raiz.mainloop()


if __name__ == "__main__":
    iniciar()
