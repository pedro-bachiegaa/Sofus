# Ideias: o que o servidor pode monitorar

Conversa de 12/10/2026. Três ideias, nesta ordem:

1. Ônibus (Circular 4)
2. WhatsApp da namorada
3. Localização do pai (Buscar)

Todas avisam pelo caminho que já existe: a rota `/api/notificar` manda o aviso
para o chat, o push no celular e a voz no widget do PC.

---

## 1. Ônibus: "quanto tempo pro Circular 4 passar?"

**A linha:** Circular 4, da Viação Fervima, em Taboão da Serra. O Pedro usa o
Cittamobi e às vezes o Moovit.

**Ideia central:** o Pedro **não diz onde está**. O Sofos descobre sozinho,
acha os pontos perto dele e responde, por exemplo: "tem um ponto a 150 m, e o
4 passa em 5 minutos". Isso vale para o Circular 4 e para **qualquer outra
linha** que ele perguntar, em qualquer lugar, não só perto de casa.

**Como o Sofos sabe onde ele está:**
- **No chat do celular:** a página pega a localização na hora da pergunta,
  sem ele dizer nada. O iPhone pede permissão só na primeira vez.
- **Por voz no widget do PC, ou se a página não conseguir:** a mesma
  biblioteca `pyicloud` da ideia 3 lê onde está o **iPhone do próprio
  Pedro** no Buscar. O mesmo login serve para as duas coisas.

**O problema:** não existe API pública.
- Taboão não publica dados abertos como a SPTrans, que tem a API Olho Vivo,
  mas essa só cobre a cidade de São Paulo.
- O Cittamobi não tem acesso para desenvolvedores.
- A Fervima e a Pirajuçara também têm parceria com um app chamado BusInfo, que
  dá para testar se o Cittamobi falhar.

### Etapa 1: descobrir de onde o Cittamobi tira a previsão
Fazer com o iPhone na mão, no Wi-Fi de casa, em uns 20 minutos.

1. Instalar o mitmproxy no PC, num ambiente separado que não mexe no Sofos, escutando na porta `8080`.
2. No iPhone:
   - Ir em Ajustes → Wi-Fi → (i) da rede → Configurar Proxy → Manual.
   - Colocar o servidor `192.168.15.177` (o PC na rede de casa) e a porta `8080`.
   - Talvez dê para fazer de qualquer Wi-Fi usando o IP do PC no
     Tailscale (`100.68.70.18`), mas isso ainda não foi testado.
3. Abrir `mitm.it` no Safari, instalar o perfil e ligar a confiança dele em
   Ajustes → Geral → Sobre → Ajustes de Confiança de Certificados.
4. No Cittamobi, passar por **três telas**. No PC, aparecem os pedidos que o
   app fez e as respostas de cada uma.
   - "Pontos perto de mim": a busca de pontos pela localização.
   - Um ponto aberto, com as previsões de todas as linhas que passam nele.
   - A busca de uma linha pelo nome, como o Circular 4.
5. **No fim, desligar o proxy e apagar o perfil.** Com o proxy ligado e o PC
   desligado, o iPhone fica sem internet nesse Wi-Fi.

O que fazer com o resultado:
- **A previsão aparece:** guardar as respostas como exemplo e seguir para a
  etapa 2.
- **O app recusa a conexão** (bloqueio contra inspeção): tentar o Moovit e o
  BusInfo do mesmo jeito.
- **Nenhum funciona:** o servidor roda um Android virtual com o app aberto e lê
  a tela. Funciona, mas pesa no notebook e quebra quando o app muda o visual.

Esse é um uso não oficial do app. Para uso pessoal e com poucas consultas é
aceitável, mas pode parar de funcionar se o Cittamobi mudar algo.

**Resultado (13/10):**
- **Cittamobi:** a conexão passou pelo proxy, mas o conteúdo vai cifrado de
  novo dentro do HTTPS, com uma chave nova a cada pedido. Não dá para usar
  sem abrir o app.
- **Moovit:** funciona. O formato é Thrift binário, sem cifra extra. A
  autenticação são duas chaves fixas da instalação do Pedro, guardadas em
  `secrets/moovit.json`. Repetir o pedido direto do PC funcionou.
- **Pegadinha:** o iPhone usa o DNS do AdGuard. Pelo proxy, esse DNS falha e
  o app fica sem internet. Foi preciso deixar o AdGuard passar direto, sem
  interceptar.

Os detalhes de cada pedido estão no topo do `onibus.py`. As respostas reais
estão em `tests/fixtures/moovit/`.

### Etapa 2: o módulo `onibus.py` (feita em 13/10, pelo Moovit)
- Raio de busca: 800 m. A caminhada é a distância em linha reta × 1,3,
  a 75 m por minuto.
- Quando o ônibus está com GPS, usa a previsão. Quando não está, avisa
  que é o horário da tabela.
- A primeira consulta numa região leva uns 5 s, porque baixa os pontos e as
  linhas. Esses dados ficam em `data/moovit/`, guardados por revisão do
  Moovit. As consultas seguintes levam menos de 1 s.

Plano original:
- Com a localização em mãos:
  1. Busca os pontos próximos.
  2. Fica só com os pontos onde passa a linha pedida.
  3. Pega a previsão e calcula a distância a pé.
- Responde com o melhor ponto, considerando a distância e o tempo até o
  ônibus passar. Se ele não alcança o ponto a pé a tempo, avisa e sugere o
  próximo ônibus.
- Guarda a previsão por uns 20 segundos, para não repetir a consulta à toa.
- Quem calcula o tempo é o código, não a IA, que é a regra de sempre do Sofos.
- Os testes usam as respostas guardadas na etapa 1.

### Etapa 3: perguntar pelo chat (feita em 13/10)
- **Regra:** `onibus.linha_pedida`. Precisa de uma palavra de pergunta
  ("quanto tempo", "quando passa", "cadê", "tá vindo"…) e de uma linha ou
  da palavra ônibus. Assim, "peguei o ônibus", que é resposta da rotina,
  não cai aqui.
- **Sem linha na pergunta:** "cadê o ônibus?" usa o Circular 4
  (`SOFOS_ONIBUS_LINHA_PADRAO`).
- **No celular:** se a frase parece de ônibus, a página pega o GPS e manda
  `lat`/`lon` no `/api/chat`.
- **No widget:** ainda não usa o Buscar (`pyicloud`). Por enquanto usa a
  localização de casa (`SOFOS_CASA_LAT`/`SOFOS_CASA_LON` no `.env`), que
  também serve de reserva quando o celular não consegue o GPS.

Plano original:
- **Frases:** "quanto tempo pro Circular 4?", "quando passa o circular?",
  "cadê o ônibus?". São reconhecidas por regra, como as outras rotas.
- Também vale para outras linhas: "quanto falta pro [qualquer linha]?".
- **No celular:** quando a frase é sobre ônibus, a página pega a localização
  e manda junto, sem o Pedro dizer onde está.
- **No widget do PC:** pega a localização do iPhone pelo Buscar. Se não
  conseguir, usa a de casa.
- **Exemplo de resposta:** "O Circular 4 passa no ponto da Rua X, a 200 m de
  você, em 7 minutos. O próximo vem em 22."
- **Sem previsão em tempo real:** avisar que é só o horário da tabela.

### Etapa 4: o servidor monitorando (feita em 13/10, `onibus_aviso.py`)
- **Pedidos:**
  - "me avisa quando o C4 estiver a 5 minutos" → avisa com 5 minutos.
  - Sem número ("me avisa quando o ônibus estiver chegando", "…hora de
    sair") → avisa quando faltar o tempo a pé até o ponto + 2 minutos.
  - "cancela o aviso do ônibus" desliga o aviso.
- **O que ele acompanha:** a viagem que dá para pegar, pelo id da viagem no
  Moovit. Assim, um ônibus que está perto mas não dá tempo de alcançar não
  dispara o aviso. Se essa viagem sumir, passa para a próxima.
- **Ritmo:** consulta a cada 30 s, por no máximo 1 h. Se o Moovit falhar 5
  vezes seguidas, desiste e avisa.
- **Onde o aviso chega:**
  - Pedido pelo celular: chat + push.
  - Pedido pelo widget: fala, com o "!" da capivara.
- **Limite:** os avisos ficam só em memória e somem se o processo reiniciar.
- **Sentido:** segue a mesma regra das perguntas, inclusive o "sentido pra
  casa".

**Sentido pra casa (13/10):** longe de casa, a resposta traz só o sentido
em que o ônibus ainda passa perto de casa depois do ponto de embarque. Isso
vem do itinerário do Moovit (entidade tipo 13). Em casa, mostra os dois
sentidos. "Sentido X" na pergunta escolhe à mão.

Plano original:
- **Pedido avulso:** "me avisa quando o Circular 4 estiver a 5 minutos". O
  servidor consulta a cada 30 segundos e manda um push e um aviso no widget.
- **Depois, se quiser:** o aviso automático nos dias e horários em que o Pedro
  costuma pegar o ônibus, usando a rotina dele.

**Decidido (12/10):** não há ponto fixo. O Sofos usa a localização e funciona
para qualquer linha.

---

## 2. WhatsApp da namorada: o Sofos avisa quando ela mandar mensagem

**Ideia:** às vezes o Pedro está em casa, sem relógio e longe do celular. O
widget falaria "a [nome] te mandou mensagem".

**Como fazer:**
- O iPhone não deixa nenhum app ou atalho ler mensagens nem notificações do
  WhatsApp. Por isso a automação "ao receber mensagem" do app Atalhos não
  serve: ela só funciona com iMessage e SMS.
- O único caminho é o servidor entrar como um "WhatsApp Web" do Pedro, usando
  a biblioteca Baileys ou a whatsapp-web.js. O QR code é escaneado uma vez só.
- O código ignora todas as outras conversas e não guarda nada.

**Riscos e cuidados:**
- O WhatsApp não permite isso oficialmente. Os bloqueios acontecem
  principalmente com quem manda mensagem em massa. Só ler as próprias
  mensagens é bem mais tranquilo, mas o risco não é zero, e é o número do
  Pedro.
- Se usar a Baileys, tem que ser a versão **6.7.22 ou mais nova**. As
  anteriores têm uma falha grave (CVE-2026-48063, de agosto de 2026) que
  permite forjar mensagens.
- Dá para avisar só quando o Pedro estiver em casa, por exemplo quando o
  iPhone estiver no Wi-Fi de casa.

**Falta decidir:** o widget só avisa que chegou mensagem ou lê o texto em voz
alta? Ler em voz alta deixa a mensagem dela audível para quem estiver na sala.

---

## 3. Localização do pai: "seu pai saiu do trabalho, está passando perto do shopping, está a 5 minutos de casa"

**Situação:** o pai está no Compartilhamento Familiar do Pedro e aparece no
Buscar do iPhone. Ele sai do trabalho às 17h.

**Caminho A (preferido, não precisa mexer no celular dele):**
- Como ele é da família, o iPhone dele aparece na lista de dispositivos do
  iCloud. A biblioteca `pyicloud` (não oficial) lê a localização dali.
- A partir das 17h, o servidor consulta a cada 1 ou 2 minutos e reconhece as
  etapas: saiu do trabalho, perto do shopping, a 5 minutos de casa.
- O tempo até em casa vem de uma API de rotas, como OSRM, OpenRouteService ou
  Google.
- **Desvantagens:**
  - O servidor precisa da conta Apple do Pedro, com o código de verificação
    em duas etapas.
  - O login expira de tempos em tempos e precisa ser refeito.
  - A Apple pode mudar algo e quebrar a biblioteca.

**Caminho B (mais confiável, mas mexe no celular dele):**
- No app Atalhos do iPhone dele, criar automações como "ao sair do trabalho"
  e "ao chegar perto do shopping", que chamam o `/api/notificar`.
- O "a 5 minutos de casa" vira uma área em volta de casa.
- O celular dele precisa alcançar o servidor: instalar o Tailscale nele ou
  liberar só a rota de aviso, com senha.

**Combinar com o pai antes**, já que é a localização dele.

---

## Ordem combinada
1. Ônibus: útil todo dia e não arrisca nenhuma conta. Começa pela etapa 1,
   com o mitmproxy.
2. WhatsApp ou pai: escolher depois do ônibus.
