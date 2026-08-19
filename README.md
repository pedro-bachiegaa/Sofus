# Sofos

Agente pessoal que roda como um app web local, com memória persistente
(conversa e fatos que você ensina a ele) e uma base de conhecimento que você
pode alimentar (ex: artigos da Wikipédia). Roda com um modelo de IA **gratuito
e local** via [Ollama](https://ollama.com) — nenhuma chave de API, nenhum
custo por uso.

Foco principal: auxiliar nos seus projetos existentes (por enquanto, sem
busca na internet).

## Pré-requisitos

- Python 3.10 ou mais recente instalado.
- [Ollama](https://ollama.com) instalado e rodando (já feito nesta máquina).
- O modelo `qwen2.5:7b` baixado (já feito nesta máquina — download de ~4,7GB).

Como não há placa de vídeo dedicada neste PC, o modelo roda na CPU: as
respostas saem mais devagar que num serviço pago na nuvem (a maioria das
respostas leva de 10 a 30 segundos). Se ficar lento demais, dá pra trocar
para um modelo menor e mais rápido (`llama3.2:3b`) editando `OLLAMA_MODEL`
no arquivo `.env`.

## Passo 1 — Configurar o projeto

Abra o PowerShell nesta pasta e rode:

```powershell
python -m venv venv
.\venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
```

Não é preciso editar o `.env` a menos que queira trocar o modelo.

## Passo 2 — Rodar o Sofos

Com o ambiente virtual ativado (você verá `(venv)` no início da linha do
PowerShell) e o Ollama rodando em segundo plano:

```powershell
uvicorn app:app --reload
```

Abra http://localhost:8000 no navegador.

## Passo 3 — Testar

1. Mande uma mensagem qualquer e confirme que a resposta aparece aos poucos
   (streaming), não tudo de uma vez.
2. Diga algo como "lembre que meu time de futebol favorito é o Flamengo" e
   confirme que o Sofos reconhece que guardou.
3. Pare o servidor (Ctrl+C), rode `uvicorn app:app --reload` de novo e
   recarregue a página: a conversa anterior deve continuar lá.
4. Pergunte "qual é o meu time de futebol favorito?" — a resposta correta
   confirma que a memória está sendo usada de verdade, não só guardada à toa.

Se quiser conferir com os próprios olhos, instale o programa gratuito
"DB Browser for SQLite" e abra o arquivo `sofos.db` — dá pra ver as tabelas
`messages`, `memories` e `knowledge` populadas.

## Estudar um assunto (base de conhecimento)

Peça algo como "estude sobre [assunto]" e o Sofos busca o artigo da
Wikipédia em português e guarda o conteúdo permanentemente (tabela
`knowledge`, com busca de texto completo via SQLite FTS5). Depois, pergunte
sobre o assunto — ele consulta o que já estudou antes de responder.

## Acessar pelo celular (mesma rede Wi-Fi)

Primeiro, libere a porta no firewall do Windows **uma única vez** — abra o
PowerShell **como Administrador** e rode:

```powershell
New-NetFirewallRule -DisplayName "Sofos" -Direction Inbound -LocalPort 8000 -Protocol TCP -Action Allow
```

Depois, sempre que quiser acesso pelo celular, rode o servidor assim:

```powershell
uvicorn app:app --host 0.0.0.0 --reload
```

Descubra o IP local do seu PC (`ipconfig`, campo "Endereço IPv4") e acesse
`http://<esse-ip>:8000` pelo navegador do celular, na mesma rede Wi-Fi.

## Próximos passos (roadmap)

- **Voz**: novos endpoints de fala-para-texto e texto-para-fala,
  reaproveitando `stream_reply`.
- **Visão**: modelos Ollama multimodais (ex: `llama3.2-vision`) aceitam
  imagens nas mensagens — daria para estender o chat para receber fotos.
- **Mobile nativo**: o app já funciona no navegador do celular; futuramente
  dá para empacotar a mesma interface como app instalável.
- **Trocar para um modelo mais forte** (ex: Claude via API) no futuro é só
  reescrever `llm_client.py` — o resto do app (banco, memória, front-end)
  não muda.
