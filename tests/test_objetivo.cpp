// Pruebas de `algorithms::objetivo.hpp`: conversión de euros a céntimos, primer
// desplazamiento desde el domicilio (puede salir antes de su disponibilidad),
// espera en ruta, ajuste del viaje de retorno (positivo y negativo), llegada
// tarde como transición infactible, coste de dejar plazas vacías, penalización
// parabólica de `equidad-acomulativa` y selección de la variante del objetivo.
// Es el ejecutable `referee_scheduler_objetivo_tests` de CTest.

#include <cstdint>
#include <iostream>
#include <optional>

#include "referee_scheduler/algorithms/objetivo.hpp"

namespace {

using referee_scheduler::algorithms::EstadoArbitro;
using referee_scheduler::algorithms::ParametrosObjetivo;
using referee_scheduler::algorithms::VarianteObjetivo;
using referee_scheduler::algorithms::a_centimos;
using referee_scheduler::algorithms::coste_asignar;
using referee_scheduler::algorithms::coste_dejar_vacia;
using referee_scheduler::algorithms::nombre_variante;
using referee_scheduler::algorithms::penalizacion_equidad_centimos;
using referee_scheduler::algorithms::variante_desde_texto;
using referee_scheduler::algorithms::variante_disponible;
using referee_scheduler::domain::Rol;

int fallos = 0;

/// Registra un fallo sin abortar: así se ven todos los problemas de una vez.
void comprobar(bool condicion, const char* mensaje) {
    if (!condicion) {
        std::cerr << "FALLO: " << mensaje << '\n';
        ++fallos;
    }
}

/// Comprueba que una transición factible devuelve exactamente `esperado`.
void comprobar_coste(const std::optional<std::int64_t>& obtenido,
                     std::int64_t esperado,
                     const char* mensaje) {
    if (!obtenido.has_value()) {
        std::cerr << "FALLO: " << mensaje << " (devolvio nullopt)\n";
        ++fallos;
        return;
    }
    if (*obtenido != esperado) {
        std::cerr << "FALLO: " << mensaje << " (esperado " << esperado
                  << ", obtenido " << *obtenido << ")\n";
        ++fallos;
    }
}

/// Construye el registro de 4 B de un árbitro en una sede y minuto dados.
EstadoArbitro arbitro_en(int sede_id, int minuto_liberacion) {
    EstadoArbitro arbitro{};
    arbitro.sede_id = static_cast<std::uint32_t>(sede_id);
    arbitro.minuto_liberacion = static_cast<std::uint32_t>(minuto_liberacion);
    return arbitro;
}

} // namespace

int main() {
    const ParametrosObjetivo por_defecto{}; // k = 14 c/min, epsilon = 1 c

    // --- Conversión euros -> céntimos -------------------------------------
    comprobar(a_centimos(8.0) == 800, "8 euros deben ser 800 centimos");
    comprobar(a_centimos(18.5) == 1850, "18,5 euros deben ser 1850 centimos");
    comprobar(a_centimos(12.345) == 1235, "12,345 euros deben redondear a 1235 centimos");
    comprobar(a_centimos(0.0) == 0, "0 euros deben ser 0 centimos");
    comprobar(a_centimos(0.004) == 0, "0,004 euros deben redondear a 0 centimos");
    comprobar(a_centimos(0.005) == 1, "0,005 euros deben redondear a 1 centimo");
    // k = 14 c/min son 14 * 60 = 840 c/h = 8,4 EUR/h.
    comprobar(a_centimos(8.4) == referee_scheduler::algorithms::kCentimosPorMinuto * 60,
              "la conversion debe ser coherente con k = 14 c/min");

    // --- Primer desplazamiento: puede salir antes de su disponibilidad ------
    // Arbitro en su domicilio (7), disponible a las 540 (9:00). Viaje de 10 min,
    // partido a las 610. Sale de casa a las 600 y llega justo: no hay espera.
    // Coste = 1 + 10*14 + (12-0)*14 = 309.
    comprobar_coste(
        coste_asignar(por_defecto, arbitro_en(7, 540), 7, 610, 10, 12, 0,
                      0, 0.0),
        309, "primer desplazamiento: solo se cobra el viaje y el retorno");

    // El viaje puede empezar antes de la disponibilidad: disponible a las 9:00,
    // dos horas de viaje y partido a las 9:00. Sale a las 7:00, asi que es
    // factible y no hay espera. Coste = 1 + 120*14 + (120-0)*14 = 3361.
    comprobar_coste(
        coste_asignar(por_defecto, arbitro_en(7, 540), 7, 540, 120, 120, 0,
                      0, 0.0),
        3361, "el primer partido se alcanza aunque el viaje empiece antes de la disponibilidad");

    // Pero no puede arbitrar antes de estar disponible: a las 8:59 no vale.
    comprobar(
        !coste_asignar(por_defecto, arbitro_en(7, 540), 7, 539, 10, 0, 0,
                       0, 0.0).has_value(),
        "no puede empezar un partido antes de su disponibilidad");

    // Un partido muy posterior: sale de casa mas tarde, sin espera.
    // Coste = 1 + 10*14 + (10-0)*14 = 281.
    comprobar_coste(
        coste_asignar(por_defecto, arbitro_en(7, 540), 7, 1080, 10, 10, 0,
                      0, 0.0),
        281, "un partido lejano no genera espera: se sale de casa a tiempo");

    // Contraste: si ya esta en una sede (no en su domicilio), el mismo viaje de
    // 120 min desde las 9:00 llega a las 11:00 y no vale para un partido a las
    // 10:00. Es la diferencia entre poder salir antes y estar ya en ruta.
    comprobar(
        !coste_asignar(por_defecto, arbitro_en(3, 540), 7, 600, 120, 0, 0,
                       0, 0.0).has_value(),
        "desde una sede el viaje empieza al quedar libre y puede llegar tarde");

    // --- En ruta: la espera sí es tiempo muerto ----------------------------
    // Sede actual 3 (no es su domicilio), libre a las 600. Viaje 10, inicio
    // 630 -> espera 20. Retorno nuevo 12, anterior 5.
    // Coste = 1 + (10+20)*14 + (12-5)*14 = 519.
    comprobar_coste(
        coste_asignar(por_defecto, arbitro_en(3, 600), 7, 630, 10, 12, 5,
                      0, 0.0),
        519, "en ruta: se cobra viaje, espera y ajuste de retorno");

    // --- Ajuste de retorno negativo ---------------------------------------
    // La nueva sede (retorno 2) está mas cerca de casa que la anterior (9).
    // Coste = 1 + (4+6)*14 + (2-9)*14 = 43. Sigue siendo >= epsilon.
    {
        const auto coste = coste_asignar(por_defecto, arbitro_en(3, 0), 7, 10,
                                         4, 2, 9, 0, 0.0);
        comprobar_coste(coste, 43, "el ajuste de retorno puede ser negativo");
        comprobar(coste.has_value() && *coste >= referee_scheduler::algorithms::kEpsilonCentimos,
                  "ninguna transicion factible puede bajar del epsilon");
    }

    // --- Llegada tarde -----------------------------------------------------
    comprobar(!coste_asignar(por_defecto, arbitro_en(3, 600), 7, 609, 10, 0, 0,
                             0, 0.0).has_value(),
              "llegar despues del inicio debe devolver nullopt");

    // Llegar justo a la hora es factible y la espera es 0.
    // Coste = 1 + 10*14 + 0 = 141.
    comprobar_coste(coste_asignar(por_defecto, arbitro_en(3, 600), 7, 610,
                                  10, 0, 0, 0, 0.0),
                    141, "llegar justo a la hora debe ser factible");

    // --- Sin viaje ni espera: queda solo el epsilon ------------------------
    comprobar_coste(coste_asignar(por_defecto, arbitro_en(7, 600), 7, 600,
                                  0, 0, 0, 0, 0.0),
                    referee_scheduler::algorithms::kEpsilonCentimos,
                    "sin tiempo consumido el coste es el epsilon");

    // --- Parametros personalizados ----------------------------------------
    {
        ParametrosObjetivo sin_k{};
        sin_k.centimos_por_minuto = 0;
        comprobar_coste(coste_asignar(sin_k, arbitro_en(7, 540), 7, 900, 10,
                                      30, 0, 0, 0.0),
                        1, "con k = 0 solo queda el epsilon");

        ParametrosObjetivo con_k{};
        con_k.centimos_por_minuto = 10;
        con_k.epsilon_centimos = 0;
        // Primer partido: 1 + (5+0)*10 + (5-0)*10 con epsilon 0.
        comprobar_coste(coste_asignar(con_k, arbitro_en(7, 540), 7, 600, 5,
                                      5, 0, 0, 0.0),
                        100, "k y epsilon personalizados deben usarse");
    }

    // --- Plazas sin cubrir -------------------------------------------------
    comprobar(coste_dejar_vacia(por_defecto, Rol::Principal, 2500) == std::nullopt,
              "una plaza principal no puede quedar vacia");

    comprobar_coste(coste_dejar_vacia(por_defecto, Rol::Asistente, 1850), 1850,
                    "una plaza secundaria cuesta su retribucion");
    comprobar_coste(coste_dejar_vacia(por_defecto, Rol::Anotador, 900), 900,
                    "el rol anotador tambien puede abandonarse");
    comprobar_coste(coste_dejar_vacia(por_defecto, Rol::JuezLinea, 1200), 1200,
                    "el rol juez de linea tambien puede abandonarse");
    comprobar_coste(coste_dejar_vacia(por_defecto, Rol::Asistente, 0), 0,
                    "una plaza sin retribucion no suma coste");

    // --- Penalización parabólica de EquidadAcomulativa ---------------------
    {
        ParametrosObjetivo equidad{};
        equidad.variante = VarianteObjetivo::EquidadAcomulativa;
        // Beta potencia de dos: los productos son exactos en binario y el
        // floor no depende de redondeos de coma flotante.
        const double beta = 1.0 / 1024.0;

        // Primer partido desde casa: base 309 + Delta P.
        // G_pre = 0, R = 1200 -> +60 bloques -> G_post = 1200 céntimos.
        // Delta P = floor(1200^2 / 1024) = floor(1406.25) = 1406.
        comprobar_coste(
            coste_asignar(equidad, arbitro_en(7, 540), 7, 610, 10, 12, 0,
                          1200, beta),
            309 + 1406,
            "primer partido con equidad: base de tiempo + Delta P");

        // Partido sucesivo (ya no está en casa): base 519 + Delta P.
        // G_pre = 60 bloques = 1200 céntimos; R = 2500 -> +125 bloques ->
        // G_post = 185 bloques = 3700 céntimos.
        // Delta P = floor((3700^2 - 1200^2) / 1024)
        //         = floor(12 250 000 / 1024) = 11962.
        EstadoArbitro en_ruta = arbitro_en(3, 600);
        en_ruta.ganancia_acomulada_bits = 60;
        comprobar_coste(
            coste_asignar(equidad, en_ruta, 7, 630, 10, 12, 5, 2500, beta),
            519 + 11962,
            "partido sucesivo con equidad: base de tiempo + Delta P");

        // Se reconstruye desde los bits cuantizados, no desde la R cruda:
        // G_pre = 5 bloques = 100 céntimos; R = 1230 -> floor(1240/20) = 62
        // bloques -> G_post = 67 bloques = 1340 céntimos; R_ef = 1240.
        // Delta P = floor((1340^2 - 100^2) / 1024)
        //         = floor(1 785 600 / 1024) = 1743.
        // La base sin viaje ni espera es el épsilon (1). Total 1744.
        EstadoArbitro quantizado = arbitro_en(7, 600);
        quantizado.ganancia_acomulada_bits = 5;
        comprobar_coste(
            coste_asignar(equidad, quantizado, 7, 600, 0, 0, 0, 1230, beta),
            1 + 1743,
            "Delta P usa la ganancia cuantizada del estado, no la R sin redondear");

        // Saturación: G_pre = 2040 bloques; R = 1200 añadiría 60 pero el tope
        // deja G_post = 2047. R_ef = 7 bloques = 140 céntimos.
        // Delta P = floor((40940^2 - 40800^2) / 1024)
        //         = floor(11 443 600 / 1024) = 11175.
        EstadoArbitro saturado = arbitro_en(7, 600);
        saturado.ganancia_acomulada_bits = 2040;
        comprobar_coste(
            coste_asignar(equidad, saturado, 7, 600, 0, 0, 0, 1200, beta),
            1 + 11175,
            "la saturacion recorta tambien el incremento efectivo de Delta P");

        // Ya en el tope: G_post == G_pre -> Delta P = 0.
        EstadoArbitro al_tope = arbitro_en(7, 600);
        al_tope.ganancia_acomulada_bits = 2047;
        comprobar_coste(
            coste_asignar(equidad, al_tope, 7, 600, 0, 0, 0, 1200, beta),
            1, "en el tope de ganancia no hay penalizacion adicional");

        // R < 10 céntimos redondea a 0 bloques: no hay incremento -> Delta P = 0.
        EstadoArbitro sin_incremento = arbitro_en(7, 600);
        sin_incremento.ganancia_acomulada_bits = 60;
        comprobar_coste(
            coste_asignar(equidad, sin_incremento, 7, 600, 0, 0, 0, 9, beta),
            1, "una retribucion que redondea a 0 bloques no genera Delta P");

        // Beta = 0 deja el coste igual que Tiempo.
        comprobar_coste(
            coste_asignar(equidad, arbitro_en(7, 540), 7, 610, 10, 12, 0,
                          1200, 0.0),
            309, "con beta 0 EquidadAcomulativa coincide con Tiempo");

        // Infactibilidad igual que Tiempo.
        comprobar(
            !coste_asignar(equidad, arbitro_en(3, 600), 7, 609, 10, 0, 0,
                           1200, beta).has_value(),
            "una llegada tarde sigue siendo infactible con equidad");

        // La penalización nunca es negativa y el coste no baja del épsilon.
        comprobar(penalizacion_equidad_centimos(0, 60, beta) == 1406,
                  "penalizacion directa desde los bits (0 -> 60)");
        comprobar(penalizacion_equidad_centimos(60, 185, beta) == 11962,
                  "penalizacion directa desde los bits (60 -> 185)");
    }

    // --- Plazas vacías con EquidadAcomulativa -----------------------------
    {
        ParametrosObjetivo equidad{};
        equidad.variante = VarianteObjetivo::EquidadAcomulativa;

        comprobar(coste_dejar_vacia(equidad, Rol::Principal, 2500) ==
                      std::nullopt,
                  "con equidad una principal vacia sigue siendo invalida");
        comprobar_coste(coste_dejar_vacia(equidad, Rol::Asistente, 1850), 1850,
                        "con equidad una secundaria vacia cuesta su R");
        comprobar_coste(coste_dejar_vacia(equidad, Rol::Anotador, 0), 0,
                        "con equidad una secundaria sin retribucion cuesta 0");
    }

    // --- Selección de variante ---------------------------------------------
    comprobar(por_defecto.variante == VarianteObjetivo::Tiempo,
              "la variante por defecto debe ser tiempo");
    comprobar(variante_disponible(VarianteObjetivo::Tiempo),
              "la variante tiempo debe estar implementada");
    comprobar(!variante_disponible(VarianteObjetivo::EquidadMedia),
              "la variante equidad-media aun debe estar pendiente");
    comprobar(variante_disponible(VarianteObjetivo::EquidadAcomulativa),
              "la variante equidad-acomulativa ya debe estar implementada");
    comprobar(nombre_variante(VarianteObjetivo::Tiempo) == "tiempo",
              "el nombre de la variante tiempo");
    comprobar(nombre_variante(VarianteObjetivo::EquidadMedia) ==
                  "equidad-media",
              "el nombre de la variante equidad-media");
    comprobar(nombre_variante(VarianteObjetivo::EquidadAcomulativa) ==
                  "equidad-acomulativa",
              "el nombre de la variante equidad-acomulativa");
    comprobar(variante_desde_texto("tiempo") == VarianteObjetivo::Tiempo,
              "el CLI debe reconocer tiempo");
    comprobar(variante_desde_texto("equidad-media") ==
                  VarianteObjetivo::EquidadMedia,
              "el CLI debe reconocer equidad-media");
    comprobar(variante_desde_texto("equidad-acomulativa") ==
                  VarianteObjetivo::EquidadAcomulativa,
              "el CLI debe reconocer equidad-acomulativa");
    comprobar(!variante_desde_texto("otra").has_value(),
              "el CLI debe rechazar nombres desconocidos");

    if (fallos == 0) {
        std::cout << "test_objetivo: OK\n";
    }
    return fallos == 0 ? 0 : 1;
}
