// Teclado virtual na mesa (FASE 9) — objetos em table space ([0,1]x[0,1],
// mesma convenção que o antigo grid Spotify/Notícias/Sistema/Apps usava).
// Agora É desenhado (main.js passa isso pro renderer como tableObjects) —
// virou o único conteúdo da mesa, então ocupa a área inteira em vez de só
// a metade "de perto" de quando dividia espaço com o grid de apps.
//
// Fileiras seguem o mesmo agrupamento QWERTY de um teclado físico (linha de
// cima/meio/baixo) — sem números/pontuação por agora, versão simplificada
// (letra + espaço + apagar + enviar).

const FILEIRAS = ["QWERTYUIOP", "ASDFGHJKL", "ZXCVBNM"];
const INDENTACAO_FILEIRA = [0, 0.045, 0.14];
const LARGURA_TECLA = 0.09;
const ESPACO_ENTRE_TECLAS = 0.02;
const ALTURA_TECLA = 0.2;
const GAP_ENTRE_FILEIRAS = 0.04;
const Y_FILEIRA = [0.04, 0.28, 0.52];
const Y_FILEIRA_INFERIOR = Y_FILEIRA[2] + ALTURA_TECLA + GAP_ENTRE_FILEIRAS;

export function criarObjetosTeclado() {
  const objetos = [];

  FILEIRAS.forEach((fileira, indiceFileira) => {
    const xInicial = 0.05 + INDENTACAO_FILEIRA[indiceFileira];
    [...fileira].forEach((letra, i) => {
      objetos.push({
        id: letra,
        shape: "rect",
        x: xInicial + i * LARGURA_TECLA,
        y: Y_FILEIRA[indiceFileira],
        width: LARGURA_TECLA - ESPACO_ENTRE_TECLAS,
        height: ALTURA_TECLA,
        label: letra,
        draggable: false,
        activated: false,
      });
    });
  });

  objetos.push(
    {
      id: "BACKSPACE",
      shape: "rect",
      x: 0.05,
      y: Y_FILEIRA_INFERIOR,
      width: 0.2,
      height: ALTURA_TECLA,
      label: "APAGAR",
      draggable: false,
      activated: false,
    },
    {
      id: "SPACE",
      shape: "rect",
      x: 0.27,
      y: Y_FILEIRA_INFERIOR,
      width: 0.46,
      height: ALTURA_TECLA,
      label: "ESPAÇO",
      draggable: false,
      activated: false,
    },
    {
      id: "ENTER",
      shape: "rect",
      x: 0.75,
      y: Y_FILEIRA_INFERIOR,
      width: 0.2,
      height: ALTURA_TECLA,
      label: "ENVIAR",
      draggable: false,
      activated: false,
    }
  );

  return objetos;
}
