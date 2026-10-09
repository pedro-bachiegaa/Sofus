// Sensor de presença do Sofos (PIR + botão), versão 2 do
// Documentos\Arduino\Sensor_de_prense_a — mesmos pinos e as MESMAS
// mensagens pela serial (arduino.py lê esse texto), mais:
//   - lembra ligado/desligado na EEPROM: reiniciar (a serial abrindo, falta
//     de luz) não desliga mais o sensor sozinho;
//   - aceita comandos pela serial, uma linha cada: LIGA, DESLIGA, ESTADO —
//     o Sofos liga o sensor sozinho quando o alarme está armado.
// O botão continua alternando igual.
#include <EEPROM.h>

#define pinPIR 8
#define pinBotao 7
#define pinLED 13
#define pinLED_Ativo 2  // LED indicador de sistema ligado

const int ENDERECO_ESTADO = 0;  // 1 = ligado, 0 = desligado, 0xFF = nunca gravado

bool sistemaAtivo = false;
String comando = "";

void definirAtivo(bool ativo) {
    sistemaAtivo = ativo;
    EEPROM.update(ENDERECO_ESTADO, ativo ? 1 : 0);
    Serial.print("Sistema ");
    Serial.println(sistemaAtivo ? "ATIVADO" : "DESATIVADO");
}

void lerComandos() {
    while (Serial.available() > 0) {
        char c = Serial.read();
        if (c == '\n' || c == '\r') {
            comando.trim();
            comando.toUpperCase();
            if (comando == "LIGA") {
                definirAtivo(true);
            } else if (comando == "DESLIGA") {
                definirAtivo(false);
            } else if (comando == "ESTADO") {
                Serial.print("Sistema ");
                Serial.println(sistemaAtivo ? "ATIVADO" : "DESATIVADO");
            }
            comando = "";
        } else if (comando.length() < 16) {
            comando += c;
        }
    }
}

void setup() {
    pinMode(pinPIR, INPUT);
    pinMode(pinBotao, INPUT_PULLUP);  // resistor pull-up interno
    pinMode(pinLED, OUTPUT);
    pinMode(pinLED_Ativo, OUTPUT);
    Serial.begin(9600);
    // Nunca gravado (Arduino novo/acabou de receber este programa): começa
    // ligado — o alarme só age quando está armado, ligado não incomoda.
    byte salvo = EEPROM.read(ENDERECO_ESTADO);
    sistemaAtivo = (salvo != 0);
    Serial.print("Sistema ");
    Serial.println(sistemaAtivo ? "ATIVADO" : "DESATIVADO");
}

void loop() {
    lerComandos();

    // Botão pressionado: alterna ligado/desligado
    if (digitalRead(pinBotao) == LOW) {
        definirAtivo(!sistemaAtivo);
        delay(500);  // evita leituras repetidas do botão
    }

    digitalWrite(pinLED_Ativo, sistemaAtivo ? HIGH : LOW);

    if (sistemaAtivo) {
        bool ValorPIR = digitalRead(pinPIR);
        if (ValorPIR) {
            Serial.println("Movimento detectado");
            digitalWrite(pinLED, HIGH);
        } else {
            Serial.println("Nenhum movimento");
            digitalWrite(pinLED, LOW);
        }
    } else {
        Serial.println("Sistema Desativado (Desligado manualmente).");
        digitalWrite(pinLED, LOW);
    }

    delay(500);  // pausa pra evitar leituras instáveis
}
