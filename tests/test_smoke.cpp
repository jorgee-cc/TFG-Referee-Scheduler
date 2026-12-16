// Prueba de humo del estado empaquetado de la búsqueda.
// Comprueba las garantías de layout (`EstadoArbitro` de 4 B, `Estado` de
// 2400 B y capacidad de 600 árbitros), los valores límite de cada campo, la
// cuantización y saturación de la ganancia acumulada y que copiar el estado
// con `memcpy` conserve el contenido. La arena y la función objetivo tienen su
// propio ejecutable de pruebas.

#include <cstddef>
#include <cstdint>
#include <cstring>
#include <iostream>

#include "referee_scheduler/algorithms/estado.hpp"

namespace {

using referee_scheduler::algorithms::Estado;
using referee_scheduler::algorithms::EstadoArbitro;
using referee_scheduler::algorithms::acumular_ganancia_bits;
using referee_scheduler::algorithms::incremento_ganancia_bits;
using referee_scheduler::algorithms::kCentimosPorBloqueGanancia;
using referee_scheduler::algorithms::kMaxGananciaAcomuladaBits;
using referee_scheduler::algorithms::sumar_ganancia_bits;

int fallos = 0;

/// Registra un fallo sin abortar: así se ven todos los problemas de una vez.
void comprobar(bool condicion, const char* mensaje) {
    if (!condicion) {
        std::cerr << "FALLO: " << mensaje << '\n';
        ++fallos;
    }
}

} // namespace

int main() {
    // Garantías de layout: el estado debe seguir siendo denso y copiable.
    static_assert(sizeof(EstadoArbitro) == 4);
    static_assert(sizeof(Estado) == 2400);
    static_assert(referee_scheduler::algorithms::kMaxArbitros == 600);
    static_assert(kMaxGananciaAcomuladaBits == 2047);
    static_assert(kCentimosPorBloqueGanancia == 20);

    // El estado nace a cero: ningún árbitro tiene sede, tiempo ni ganancia.
    Estado estado{};
    for (const EstadoArbitro& arbitro : estado.arbitros) {
        comprobar(arbitro.sede_id == 0, "sede_id inicial debe ser 0");
        comprobar(arbitro.minuto_liberacion == 0, "minuto_liberacion inicial debe ser 0");
        comprobar(arbitro.ganancia_acomulada_bits == 0,
                  "ganancia_acomulada_bits inicial debe ser 0");
    }

    // Valores límite de cada campo.
    estado.arbitros[0].sede_id = 1023;
    estado.arbitros[0].minuto_liberacion = 2047;
    estado.arbitros[0].ganancia_acomulada_bits = 2047;

    comprobar(estado.arbitros[0].sede_id == 1023, "sede_id debe admitir 1023");
    comprobar(estado.arbitros[0].minuto_liberacion == 2047,
              "minuto_liberacion debe admitir 2047");
    comprobar(estado.arbitros[0].ganancia_acomulada_bits == 2047,
              "ganancia_acomulada_bits debe admitir 2047");

    // Un día completo (1440 minutos) debe caber en los 11 bits del minuto.
    comprobar(1440 <= 2047, "un día de 1440 minutos debe caber en minuto_liberacion");

    // La copia es trivial (memcpy) y conserva el contenido.
    Estado copia{};
    std::memcpy(&copia, &estado, sizeof(Estado));

    comprobar(copia.arbitros[0].sede_id == 1023, "la copia debe conservar sede_id");
    comprobar(copia.arbitros[0].minuto_liberacion == 2047,
              "la copia debe conservar minuto_liberacion");
    comprobar(copia.arbitros[0].ganancia_acomulada_bits == 2047,
              "la copia debe conservar ganancia_acomulada_bits");

    // Cuantización de la retribución en bloques de 20 céntimos:
    // ΔG = floor((R + 10) / 20), redondeo al bloque más cercano.
    comprobar(incremento_ganancia_bits(0) == 0, "0 centimos son 0 bloques");
    comprobar(incremento_ganancia_bits(9) == 0, "9 centimos redondean a 0 bloques");
    comprobar(incremento_ganancia_bits(10) == 1, "10 centimos redondean a 1 bloque");
    comprobar(incremento_ganancia_bits(19) == 1, "19 centimos son 1 bloque");
    comprobar(incremento_ganancia_bits(29) == 1, "29 centimos siguen en 1 bloque");
    comprobar(incremento_ganancia_bits(30) == 2, "30 centimos redondean a 2 bloques");
    comprobar(incremento_ganancia_bits(1200) == 60,
              "1200 centimos (12 EUR) son 60 bloques");
    comprobar(incremento_ganancia_bits(40929) == 2046,
              "40929 centimos dejan 2046 bloques");
    comprobar(incremento_ganancia_bits(40930) == 2047,
              "40930 centimos ya saturan los 2047 bloques");
    comprobar(incremento_ganancia_bits(40940) == 2047,
              "el maximo representable 409,40 EUR son 2047 bloques");
    comprobar(incremento_ganancia_bits(1'000'000) == 2047,
              "retribuciones enormes se acotan a 2047 bloques");

    // Saturación: la suma nunca pasa de 2047 ni toca los campos adyacentes.
    comprobar(sumar_ganancia_bits(0, 60) == 60, "sumar sin llegar al tope");
    comprobar(sumar_ganancia_bits(2045, 5) == 2047, "la suma satura en 2047");
    comprobar(sumar_ganancia_bits(2047, 1) == 2047, "ya en el tope sigue en 2047");
    comprobar(sumar_ganancia_bits(0, 5000) == 2047, "un incremento enorme satura");

    EstadoArbitro arbitro{};
    arbitro.sede_id = 700;
    arbitro.minuto_liberacion = 1234;
    arbitro.ganancia_acomulada_bits = 2040;
    acumular_ganancia_bits(arbitro, 1200); // +60 bloques -> satura en 2047
    comprobar(arbitro.ganancia_acomulada_bits == 2047,
              "acumular una asignacion satura la ganancia en 2047");
    comprobar(arbitro.sede_id == 700,
              "la saturacion no desborda hacia sede_id");
    comprobar(arbitro.minuto_liberacion == 1234,
              "la saturacion no desborda hacia minuto_liberacion");

    EstadoArbitro otro{};
    otro.ganancia_acomulada_bits = 10;
    acumular_ganancia_bits(otro, 120); // +6 bloques
    comprobar(otro.ganancia_acomulada_bits == 16,
              "acumular suma los bloques redondeados");
    comprobar(otro.sede_id == 0 && otro.minuto_liberacion == 0,
              "acumular no toca el resto de campos");

    if (fallos == 0) {
        std::cout << "test_smoke: OK\n";
    }
    return fallos == 0 ? 0 : 1;
}
