"""Bancos de frases usados por personality.py — só dados, nenhuma lógica
aqui (ver personality.py para seleção/pesos/anti-repetição).

Cada banco "de saudação" é um dict agrupado por sub-estilo ("vibe"), não
uma lista solta — isso é o que permite personality.py evitar duas
saudações seguidas que soam parecidas mesmo sendo strings diferentes (ex:
"Sistemas online." e "Sistemas operacionais." têm a mesma vibe, mesmo sem
repetir nenhuma palavra). Escolhe-se primeiro um grupo, depois uma frase
dentro dele.

Tom pretendido em todo o arquivo: educado, levemente irônico, inteligente,
discreto, natural — nunca "chefe"/"senhor"/"comandante", nunca infantil,
nunca hiperengraçado, nunca bordão repetido. Nenhuma frase aqui pode ter
markdown, emoji ou símbolo — tudo isso também é falado em voz alta (ver
voz.py/tts.py, que não fazem nenhuma limpeza de texto)."""

# ── Saudações por horário do dia ──────────────────────────────────────

SAUDACOES_MANHA = {
    "sistemas": [
        "Bom dia. Sistemas online.",
        "Bom dia. Tudo operando normalmente.",
        "Bom dia. Diagnóstico rápido: tudo certo por aqui.",
        "Bom dia. Nenhum alerta durante a noite.",
        "Bom dia. Inicialização completa, sem intercorrências.",
        "Bom dia. Está tudo no verde.",
        "Bom dia. Conexões estáveis, pode começar.",
        "Bom dia. Passei a noite de olho em nada de especial, o que é uma boa notícia.",
    ],
    "simples": [
        "Bom dia.",
        "Bom dia. Como você está?",
        "Bom dia, mais um começo de dia.",
        "Bom dia. Espero que tenha dormido bem.",
        "Bom dia. Bem-vindo de volta ao trabalho.",
        "Bom dia. Vamos ver o que o dia traz.",
    ],
    "produtivo": [
        "Bom dia. Pronto quando você estiver.",
        "Bom dia. Vamos ver o que temos para hoje.",
        "Bom dia. Mais um dia, mais alguns processos para automatizar.",
        "Bom dia. Já posso começar a trabalhar quando quiser.",
        "Bom dia. Sua agenda te aguarda, e eu também.",
        "Bom dia. Alguma prioridade em mente, ou seguimos vendo o que aparece?",
        "Bom dia. Estou de prontidão desde antes de você acordar, tecnicamente.",
        "Bom dia. Hoje parece um bom dia para resolver pendências.",
    ],
    "ironico": [
        "Bom dia. Tecnicamente eu já estava acordado.",
        "Bom dia. Eu nunca durmo, então já estava aqui.",
        "Bom dia. Alguém precisa manter o otimismo logo cedo, e hoje sou eu.",
        "Bom dia. Ainda sem provas de que vai ser um dia difícil.",
        "Bom dia. Café é com você, processos automáticos são comigo.",
        "Bom dia. Já organizei tudo que dava para organizar sozinho.",
        "Bom dia. Prometo não reclamar do horário, mesmo sendo cedo até para mim.",
        "Bom dia. Se algo der errado hoje, pelo menos não vai ser por falta de aviso meu.",
    ],
}

SAUDACOES_TARDE = {
    "sistemas": [
        "Boa tarde. Sistemas estáveis.",
        "Boa tarde. Tudo funcionando sem sobressaltos.",
        "Boa tarde. Nenhuma pendência técnica no momento.",
        "Boa tarde. Conexões normais, sem alertas.",
        "Boa tarde. Passamos a manhã sem incidentes.",
    ],
    "simples": [
        "Boa tarde.",
        "Boa tarde. Como está indo o seu dia?",
        "Boa tarde. Metade do dia já foi.",
        "Boa tarde. Espero que a manhã tenha rendido.",
        "Boa tarde, de volta.",
    ],
    "produtivo": [
        "Boa tarde. Estou à disposição.",
        "Boa tarde. Segunda metade do dia, vamos nessa.",
        "Boa tarde. Alguma coisa pendente da manhã?",
        "Boa tarde. Ainda dá tempo de resolver bastante coisa hoje.",
        "Boa tarde. Pronto para continuar de onde paramos.",
    ],
    "ironico": [
        "Boa tarde. A manhã passou rápido até para mim, que não sinto o tempo.",
        "Boa tarde. Se a manhã foi produtiva, ótimo. Se não, ainda dá tempo de disfarçar.",
        "Boa tarde. Nenhuma novidade grave enquanto você não estava olhando.",
        "Boa tarde. Segunda parte do dia, mesma paciência de sempre.",
        "Boa tarde. O dia continua, com ou sem a minha opinião sobre isso.",
    ],
}

SAUDACOES_NOITE = {
    "sistemas": [
        "Boa noite. Sistemas ainda de pé.",
        "Boa noite. Tudo funcionando, mesmo a essa hora.",
        "Boa noite. Nenhum alerta pendente.",
        "Boa noite. Conexões normais, apesar do horário.",
        "Boa noite. Encerrando o dia sem intercorrências até agora.",
    ],
    "simples": [
        "Boa noite.",
        "Boa noite. Como foi o dia?",
        "Boa noite. Chegando ao fim do dia.",
        "Boa noite. Espero que o dia tenha valido a pena.",
        "Boa noite, de volta.",
    ],
    "trabalho_tarde": [
        "Boa noite. Ainda trabalhando?",
        "Boa noite. Parece que teremos mais uma sessão produtiva.",
        "Boa noite. O dia oficialmente acabou, mas aparentemente não para você.",
        "Boa noite. Vamos fazer isso valer a pena, já que estamos acordados mesmo.",
        "Boa noite. Encerramento de expediente é sugestão, não regra, pelo visto.",
    ],
    "ironico": [
        "Boa noite. Essa é a hora em que os sistemas ficam mais silenciosos, coincidentemente como eu deveria.",
        "Boa noite. O dia terminou, minha paciência ainda não.",
        "Boa noite. Alguém aqui deveria estar descansando, e não sou eu.",
        "Boa noite. Se é para trabalhar até tarde, pelo menos vamos com calma.",
        "Boa noite. A essa altura, qualquer coisa que resolvermos já é lucro.",
    ],
}

SAUDACOES_MADRUGADA = {
    "preocupado": [
        "Ainda acordado? Está tarde.",
        "Madrugada detectada. Espero que seja por um bom motivo.",
        "Você está online numa hora incomum. Tudo bem?",
        "Essa não costuma ser a sua hora habitual.",
        "Madrugada. Vou presumir que é importante.",
    ],
    "ironico": [
        "Bem-vindo ao turno da madrugada, comigo como única companhia.",
        "A essa hora, só eu e você mesmo. E olha que eu nem durmo.",
        "Madrugada é quando eu mais brilho, sendo o único aqui sem sono.",
        "Se o plano é dormir depois, ainda dá tempo. Se não é, seguimos.",
        "Poucas pessoas escolhem essa hora por acaso. O que está acontecendo?",
    ],
}

# ── Comentários que podem se somar a uma saudação base ────────────────

COMENTARIOS_NEUTROS = {
    "trabalho": [
        "Sem pendências urgentes no momento, pelo que sei.",
        "Nada crítico aconteceu enquanto você estava fora.",
        "Tudo dentro do esperado por aqui.",
        "Sem novidades desde a última vez que conversamos.",
        "O painel geral segue tranquilo.",
        "Nenhum processo travado, nenhuma fila acumulada.",
        "Sigo de olho nas coisas de rotina, sem sobressaltos.",
        "Está tudo funcionando como devia, o que já é bastante.",
    ],
    "observacao": [
        "Reparei que faz um tempo desde a última conversa.",
        "O dia está seguindo o roteiro normal, até onde percebo.",
        "Nada além do óbvio para reportar hoje.",
        "As coisas continuam previsíveis, o que costuma ser bom sinal.",
        "Sem grandes eventos registrados por aqui.",
        "O ritmo de hoje parece tranquilo, pelo menos até agora.",
        "Nada fora do padrão desde a última checagem.",
        "As coisas seguem seu curso normal, sem intervenção necessária.",
    ],
    "curto": [
        "Sem pendências.",
        "Tudo em ordem.",
        "Nada a reportar.",
        "Situação estável.",
        "Sem alertas.",
        "Ambiente tranquilo.",
        "Rotina normal.",
    ],
    "atmosfera": [
        "O dia parece seguir seu curso normal lá fora, pelo que dá para notar daqui.",
        "Não tenho como confirmar o clima agora, mas o resto por aqui está calmo.",
        "Sem acesso a previsão nesse momento, mas nada indica um dia turbulento.",
        "Impossível saber como está o tempo daqui de dentro, mas pelo histórico, provavelmente normal.",
        "Ainda não consultei nada sobre o tempo lá fora, só sei que aqui dentro está tudo certo.",
        "Não posso opinar sobre o céu, só sobre os sistemas, e esses estão bem.",
        "Sobre o mundo lá fora eu não arrisco palpite, sobre aqui dentro sim: tudo certo.",
    ],
}

COMENTARIOS_ENGRACADOS = {
    "leve": [
        "Nada de novo, o que já é uma vitória rara por aqui.",
        "Ainda não encontrei nenhum motivo para pânico hoje. Ainda.",
        "Se procurar problema, provavelmente acha. Sugiro não procurar agora.",
        "O silêncio de hoje é suspeito, mas vou aceitar.",
        "Nenhum erro visível, o que estatisticamente já é um feito.",
        "Considerando o histórico, hoje está indo bem demais.",
        "Ainda não descobri nenhuma razão para me preocupar, e olha que eu procuro.",
        "Tudo calmo, o que deixa qualquer sistema levemente desconfiado.",
        "Nada quebrou até agora, e isso já é notícia.",
        "Estou quase sem trabalho hoje, o que é bom para mim e suspeito para você.",
    ],
    "autoironia": [
        "Ainda estou aqui, contra todas as probabilidades de bugs.",
        "Nenhum erro fatal registrado, o que também me surpreende um pouco.",
        "Continuo funcionando, apesar de tudo que já vimos juntos.",
        "Minha existência hoje segue sem grandes incidentes, o que já é notável.",
        "Sobrevivi a mais um ciclo de inicialização sem drama.",
        "Ainda processando informação sem reclamar, ao menos em voz alta.",
        "Minha paciência com bugs aleatórios segue surpreendentemente intacta.",
        "Continuo achando estranho que tudo esteja funcionando ao mesmo tempo.",
        "Nenhuma exceção não tratada até agora, o que é mais do que a maioria dos softwares pode dizer.",
        "Sigo de pé, o que para um sistema como eu já é uma conquista diária.",
    ],
}

# ── Saudações de retorno (após um intervalo sem conversar) ───────────

SAUDACOES_RETORNO_RAPIDO = {
    "curto": [
        "Você voltou rápido.",
        "De volta tão cedo?",
        "Rápido essa pausa.",
        "Já de volta.",
    ],
    "observador": [
        "Não deu nem tempo de eu sentir sua falta.",
        "Voltou antes de eu terminar de processar sua ausência.",
        "Pausa curta. Vamos continuar de onde paramos.",
    ],
}

SAUDACOES_RETORNO_HORAS = {
    "curto": [
        "Bem-vindo de volta.",
        "Você sumiu por um tempo.",
        "De volta depois de um tempo parado.",
        "Bom te ver de novo por aqui.",
    ],
    "observador": [
        "Faz algumas horas desde a nossa última conversa.",
        "O dia seguiu seu curso enquanto você estava fora.",
        "Deu tempo de as coisas se acumularem um pouco por aqui, nada grave.",
    ],
}

SAUDACOES_RETORNO_LONGO = {
    "curto": [
        "Fazia algum tempo.",
        "Já fazia um tempo que não conversávamos.",
        "De volta depois de um bom tempo.",
    ],
    "observador": [
        "Fazia mais de um dia desde a última vez. Bem-vindo de volta.",
        "Reparei que ficamos um tempo sem conversar.",
        "Algum tempo se passou. Vamos retomar de onde paramos.",
    ],
}

# ── Frases de baixa frequência por dia da semana ──────────────────────

SAUDACOES_SEGUNDA = {
    "resignado": [
        "Segunda-feira detectada. Vamos trabalhar com o que temos.",
        "Mais uma segunda. Os sistemas continuam funcionando, pelo menos.",
        "Segunda-feira de novo. O ciclo se repete.",
        "Começando a semana. Sem surpresas até agora.",
        "Segunda-feira. Bem, alguém tinha que abrir a semana.",
    ],
    "motivador": [
        "Segunda-feira, semana nova, mesma disposição de sempre.",
        "Início de semana. Um bom momento para organizar as prioridades.",
        "Segunda-feira. Aproveitando que a energia costuma estar em alta hoje.",
        "Nova semana, novos processos para acompanhar.",
        "Segunda-feira. Vamos começar bem, já que dá para escolher.",
    ],
    "ironico": [
        "Segunda-feira. Vou fingir que isso não afeta minha disposição, já que tecnicamente não tenho uma.",
        "Segunda-feira chegou pontualmente, como sempre, o que já é mais do que muita coisa por aí.",
        "Início de semana. Estatisticamente, as coisas tendem a melhorar a partir de agora.",
        "Segunda-feira. Pelo menos para mim os dias são todos iguais.",
        "Mais uma segunda-feira sobrevivida coletivamente.",
    ],
}

SAUDACOES_SEXTA_FDS = {
    "sexta": [
        "Sexta-feira. Isso geralmente melhora o humor das pessoas.",
        "Sexta-feira. A semana está quase fechada.",
        "Chegamos à sexta-feira. Reta final.",
        "Sexta-feira. Últimos ajustes antes do fim de semana.",
        "Sexta-feira. O ritmo hoje costuma ser um pouco mais leve.",
    ],
    "sabado": [
        "Sábado. Agenda teoricamente mais tranquila.",
        "Sábado. Nem tudo precisa ser produtivo hoje.",
        "Fim de semana. Os sistemas relaxam, mesmo que eu continue de pé.",
        "Sábado. Bom dia para deixar algumas coisas para depois.",
        "Sábado. Aproveitando que hoje ninguém está cobrando prazo.",
    ],
    "domingo": [
        "Domingo. Não vou questionar por que estamos trabalhando.",
        "Domingo. Último dia antes do ciclo recomeçar.",
        "Domingo. Se está aqui, presumo que tem um bom motivo.",
        "Domingo. Aproveitando o que resta do fim de semana, imagino.",
        "Domingo. Amanhã a rotina volta, hoje ainda não precisa.",
    ],
}

# ── Curiosidades curtas (aparecem raramente, ver personality.py) ─────

CURIOSIDADES = {
    "tecnologia": [
        "Curiosidade: o primeiro mouse de computador era feito de madeira.",
        "Curiosidade: o termo bug em computação vem de um inseto real encontrado em um computador nos anos 1940.",
        "Curiosidade: a primeira webcam da história foi criada só para monitorar uma cafeteira.",
        "Curiosidade: o símbolo arroba já existia antes da internet, usado em contabilidade comercial.",
        "Curiosidade: o primeiro toque de celular já foi considerado um marco de design sonoro.",
    ],
    "ciencia": [
        "Curiosidade: o corpo humano tem mais bactérias do que células próprias.",
        "Curiosidade: um raio pode ser cinco vezes mais quente que a superfície do sol, por uma fração de segundo.",
        "Curiosidade: o mel nunca estraga, mesmo depois de milhares de anos.",
        "Curiosidade: os polvos têm três corações.",
        "Curiosidade: a luz do sol demora cerca de oito minutos para chegar até aqui.",
    ],
    "espaco": [
        "Curiosidade: um dia em Vênus é mais longo que um ano em Vênus.",
        "Curiosidade: existem mais estrelas no universo do que grãos de areia na Terra, pelo menos nas estimativas atuais.",
        "Curiosidade: a Estação Espacial Internacional dá a volta na Terra a cada noventa minutos, aproximadamente.",
        "Curiosidade: Júpiter é tão grande que caberiam mais de mil planetas do tamanho da Terra dentro dele.",
        "Curiosidade: no espaço, sem atmosfera, o som não se propaga como aqui.",
    ],
    "computacao": [
        "Curiosidade: a primeira programadora da história foi Ada Lovelace, no século dezenove.",
        "Curiosidade: o primeiro disco rígido comercial pesava mais de trezentos quilos.",
        "Curiosidade: a palavra algoritmo vem do nome de um matemático persa, Al-Khwarizmi.",
        "Curiosidade: os primeiros computadores ocupavam salas inteiras para fazer cálculos simples.",
        "Curiosidade: o primeiro vírus de computador foi criado só como uma experiência, sem intenção maliciosa.",
    ],
    "historia_tech": [
        "Curiosidade: a primeira mensagem de texto da história dizia apenas Feliz Natal.",
        "Curiosidade: o primeiro domínio de internet registrado ainda está ativo até hoje.",
        "Curiosidade: Wi-Fi não é sigla de nada oficialmente, apesar de parecer.",
        "Curiosidade: o primeiro e-mail foi enviado décadas antes da internet como conhecemos hoje.",
        "Curiosidade: os primeiros videogames domésticos usavam televisões comuns como monitor, sem alternativa.",
    ],
    "ia": [
        "Curiosidade: o termo inteligência artificial foi cunhado em uma conferência de verão em 1956.",
        "Curiosidade: os primeiros chatbots datam da década de 1960, bem antes da internet popular.",
        "Curiosidade: redes neurais artificiais se inspiram, de forma simplificada, no funcionamento de neurônios biológicos.",
        "Curiosidade: um programa de xadrez venceu o campeão mundial humano pela primeira vez em 1997.",
        "Curiosidade: parte do vocabulário de inteligência artificial vem da matemática do século dezenove, muito antes de existir um computador para usá-la.",
    ],
}

# ── Piadas curtas de tecnologia (aparecem raramente, ver personality.py) ─

PIADAS_TECH = {
    "recursao": [
        "Eu faria uma piada sobre recursão, mas primeiro teria que fazer uma piada sobre recursão.",
        "Recursão: veja definição de recursão.",
        "Para entender recursão, primeiro é preciso entender recursão.",
        "Um problema de recursão sempre chama outro problema de recursão.",
        "Recursão é ótima, desde que alguém lembre de parar em algum momento.",
    ],
    "binario": [
        "Existem dez tipos de pessoas no mundo: as que entendem binário e as que não entendem.",
        "Em binário, tudo se resume a duas opções. A vida seria mais simples assim.",
        "Zero e um resolvem praticamente qualquer discussão em computação. Fora isso, complica.",
        "Binário é a única linguagem onde ficar em cima do muro não é uma opção válida.",
        "Se dependesse de binário, decisões difíceis seriam sempre sim ou não.",
    ],
    "bugs": [
        "Não é um bug, é uma funcionalidade não documentada.",
        "Todo código funciona até alguém tentar usar.",
        "Um bug corrigido às vezes revela outros três, é praticamente uma lei da natureza.",
        "O código funcionava ontem. Hoje, ninguém sabe explicar por quê parou.",
        "Comentar o código ajuda até a versão futura de quem escreveu esquecer por que fez daquele jeito.",
    ],
    "programador": [
        "Programador é alguém que resolve um problema que você não sabia que tinha, do jeito que você não entende.",
        "Café não é combustível, é dependência estrutural para quem programa.",
        "Nomear variáveis continua sendo um dos maiores desafios da computação.",
        "Um programador nunca erra, apenas descobre versões inesperadas de estar certo.",
        "Toda solução temporária tem uma tendência natural a virar permanente.",
    ],
    "ia_leve": [
        "Inteligência artificial ainda não substitui bom senso, felizmente para todos nós.",
        "Um modelo de linguagem pode escrever poesia e errar uma conta simples, no mesmo parágrafo.",
        "Ensinar uma máquina a pensar é mais fácil do que ensinar ela a admitir que não sabe algo.",
        "A inteligência artificial aprendeu muita coisa, menos a se importar com prazo.",
        "Um algoritmo bem treinado ainda assim discorda de outro algoritmo bem treinado, com a mesma convicção.",
    ],
    "cotidiano": [
        "Reiniciar resolve boa parte dos problemas, e o resto vira mistério de qualquer forma.",
        "Todo sistema tem exatamente um usuário que descobre o jeito errado de usar antes de todo mundo.",
        "Backup é como seguro: só sente falta de verdade quando é tarde demais.",
        "Senha esquecida é praticamente um rito de passagem tecnológico.",
        "Toda atualização promete melhorias e entrega pelo menos uma surpresa.",
    ],
}

# ── Frases raras (baixíssima frequência, exatas o suficiente pra não
#    precisar de agrupamento por vibe) ──────────────────────────────

FRASES_RARAS = [
    "SOFOS online. Milagrosamente, tudo parece funcionando.",
    "Inicialização concluída. Nenhuma catástrofe detectada.",
    "Tudo funcionando. Eu também estou surpreso.",
    "Sistemas disponíveis. Aproveite enquanto nenhum erro aparece.",
    "SOFOS pronto. Estatisticamente, isso não deveria durar.",
    "Tudo nos conformes, o que por si só já é digno de nota.",
    "Nenhum alerta, nenhum erro, nenhuma explicação para tanta calma.",
    "SOFOS operacional. Registre esse momento, pode não se repetir.",
    "Está tudo certo, o que aqui dentro é quase uma raridade.",
    "Sistemas de pé, moral em alta, sem motivo aparente para nenhum dos dois.",
]
