// Cálculo de la penalización marginal de equidad de la variante
// `EquidadAcomulativa` (Delta P de una asignación).
//
// La ganancia acumulada de cada árbitro se guarda cuantizada en bloques de 20
// céntimos en `EstadoArbitro::ganancia_acomulada_bits` (11 bits, saturando en
// 2047 bloques = 409,40 EUR). Para que la suma de penalizaciones a lo largo de
// un camino sea telescópica, los ingresos previos y posteriores se reconstruyen
// siempre desde esos bits:
//
//   ganancia_previa_centimos    = ganancia_previa_bits    * 20
//   ganancia_posterior_centimos = ganancia_posterior_bits * 20
//
// La retribución efectiva R_ef es el incremento que realmente ha quedado en el
// estado, ya redondeado a bloques y saturado:
//
//   R_ef = ganancia_posterior_centimos - ganancia_previa_centimos
//
// con lo que la diferencia de cuadrados se simplifica algebraicamente:
//
//   G_post^2 - G_pre^2 = 2 * G_pre * R_ef + R_ef^2
//
// y la penalización en céntimos es:
//
//   Delta P = floor(beta * (2 * G_pre * R_ef + R_ef^2))
//
// El producto se calcula en 64 bits (el máximo de G^2 es 40940^2 ~ 1,67e9) y
// `floor` convierte el producto real con beta a céntimos enteros no negativos.
//
// Es header-only, sin memoria dinámica, porque se evalúa en el bucle caliente
// del generador de hijos.

#pragma once

#include <cassert>
#include <cmath>
#include <cstdint>

#include "referee_scheduler/algorithms/estado.hpp"

namespace referee_scheduler::algorithms
{

    /// Penalización marginal de equidad (Delta P) entre dos ganancias
    /// cuantizadas consecutivas de un árbitro, en céntimos enteros.
    ///
    /// @param ganancia_previa_bits    `ganancia_acomulada_bits` antes de asignar.
    /// @param ganancia_posterior_bits `ganancia_acomulada_bits` después de
    ///                                asignar (ya saturado a 2047).
    /// @param beta                    Constante de equidad de la jornada (>= 0).
    /// @return `floor(beta * (G_posterior^2 - G_previa^2))`, en céntimos.
    inline std::int64_t penalizacion_equidad_centimos(
        std::uint32_t ganancia_previa_bits,
        std::uint32_t ganancia_posterior_bits,
        double beta) noexcept
    {
        assert(ganancia_previa_bits <= kMaxGananciaAcomuladaBits &&
               "la ganancia previa debe caber en 11 bits");
        assert(ganancia_posterior_bits <= kMaxGananciaAcomuladaBits &&
               "la ganancia posterior debe caber en 11 bits");
        assert(ganancia_posterior_bits >= ganancia_previa_bits &&
               "la ganancia acumulada no puede disminuir");
        assert(beta >= 0.0 && "beta no puede ser negativo");

        const std::int64_t ganancia_previa_centimos =
            static_cast<std::int64_t>(ganancia_previa_bits) *
            kCentimosPorBloqueGanancia;
        const std::int64_t ganancia_posterior_centimos =
            static_cast<std::int64_t>(ganancia_posterior_bits) *
            kCentimosPorBloqueGanancia;

        // R_ef: retribución efectiva en céntimos = incremento realmente
        // almacenado en los bits, tras redondeo y saturación.
        const std::int64_t retribucion_efectiva_centimos =
            ganancia_posterior_centimos - ganancia_previa_centimos;

        // Diferencia de cuadrados simplificada: 2 * G_pre * R_ef + R_ef^2.
        // Todo en 64 bits: el máximo es 40940^2 ~ 1,67e9.
        const std::int64_t diferencia_cuadrados_centimos2 =
            2 * ganancia_previa_centimos * retribucion_efectiva_centimos +
            retribucion_efectiva_centimos * retribucion_efectiva_centimos;

        const double producto =
            beta * static_cast<double>(diferencia_cuadrados_centimos2);
        const auto penalizacion =
            static_cast<std::int64_t>(std::floor(producto));
        assert(penalizacion >= 0 &&
               "la penalizacion de equidad no puede ser negativa");
        return penalizacion;
    }

    /// Penalización de asignar una plaza a un árbitro, a partir de su estado
    /// actual (ganancia previa) y de la retribución de la plaza.
    ///
    /// Calcula la ganancia posterior con los mismos helpers que usa la
    /// transición para escribir el estado (`ganancia_resultante_bits`), de modo
    /// que la penalización y el estado nunca pueden divergir.
    inline std::int64_t penalizacion_equidad_centimos(
        const EstadoArbitro &arbitro,
        std::int64_t retribucion_centimos,
        double beta) noexcept
    {
        const std::uint32_t ganancia_previa_bits =
            arbitro.ganancia_acomulada_bits;
        const std::uint32_t ganancia_posterior_bits =
            ganancia_resultante_bits(ganancia_previa_bits,
                                     retribucion_centimos);
        return penalizacion_equidad_centimos(ganancia_previa_bits,
                                             ganancia_posterior_bits, beta);
    }

} // namespace referee_scheduler::algorithms
