// Estado empaquetado de la búsqueda: la mínima estadística suficiente del
// pasado, 4 B por árbitro (sede actual, minuto de liberación y ganancia
// acumulada cuantizada) con capacidad de compilación para 600 árbitros.
// Es trivially copyable y sin memoria dinámica, de modo que copiar un estado es
// un memcpy de 2400 B; los nodos de la búsqueda los guarda `algorithms::Arena`,
// que solo reserva las `n_arbitros` entradas del día.

#pragma once

#include <array>
#include <cassert>
#include <cstddef>
#include <cstdint>
#include <type_traits>

namespace referee_scheduler::algorithms
{

    /// Número máximo de árbitros que puede representar un estado.
    ///
    /// Fijarlo en tiempo de compilación es lo que permite que `Estado` sea
    /// trivially copyable y que copiarlo sea un único memcpy de 2400 B.
    ///
    /// Es solo la **capacidad**: el número real del día es `n_arbitros` (dato de
    /// ejecución) y la búsqueda recorre únicamente `[0, n_arbitros)`. Las ranuras
    /// sobrantes no se leen ni se copian.
    inline constexpr std::size_t kMaxArbitros = 600;

    /// Un árbitro empaquetado en 4 bytes.
    ///
    /// Es la mínima estadística suficiente del pasado para decidir sus
    /// asignaciones futuras: dónde está, cuándo queda libre y cuánta ganancia
    /// acumulada lleva (cuantizada). No guarda historial (qué partidos hizo),
    /// solo el resultado físico y económico de haberlos hecho.
    ///
    /// Reparto: 10 + 11 + 11 = 32 bits exactos.
    ///   - 10 bits de sede: 0..1023.
    ///   - 11 bits de minuto: 0..2047 (un día completo son 1440).
    ///   - 11 bits de ganancia acumulada cuantizada: 0..2047 bloques de
    ///     20 céntimos (máximo representable: 40 940 céntimos = 409,40 €).
    ///
    /// En GCC/Clang sobre x86-64 los campos ocupan, de menos a más significativo,
    /// `sede_id`, `minuto_liberacion` y `ganancia_acomulada_bits`. El estándar no
    /// garantiza ese orden; la garantía que nos importa es el tamaño, comprobado
    /// abajo.
    struct EstadoArbitro
    {
        /// Sede en la que se encuentra ahora el árbitro.
        ///
        /// En el estado inicial es su **domicilio**, que por construcción nunca
        /// es la sede de un partido (`Arbitro::domicilio_id` y
        /// `Partido::sede_id` son disjuntos). Después de cualquier asignación es
        /// la sede del último partido, nunca su domicilio. Por tanto
        /// `sede_id == domicilio` identifica exactamente el estado inicial y la
        /// función objetivo lo usa para saber que aún no ha salido de casa.
        std::uint32_t sede_id : 10;

        /// Minuto del día en que el árbitro queda libre para el siguiente partido. De las 9:00 a las 23:59 hay 900 minutos, así que 11 bits son suficientes.
        ///
        /// En el estado inicial vale `ArbitroDia::primer_inicio`, y entonces su
        /// significado es "primer minuto en que puede **arbitrar**", no la hora
        /// de salida: puede salir de casa antes para llegar a tiempo. Fuera del
        /// estado inicial es la hora a la que queda libre en la sede en la que
        /// está, y el siguiente desplazamiento empieza en ese minuto.
        std::uint32_t minuto_liberacion : 11;

        /// Ganancia acumulada del árbitro en bloques de 20 céntimos.
        ///
        /// Se inicializa a cero al comienzo de cada jornada y solo se actualiza
        /// con la variante `EquidadAcomulativa` al asignar una plaza (la rama de
        /// plaza vacía no la modifica). La actualización satura en
        /// `kMaxGananciaAcomuladaBits` (2047 bloques = 409,40 €) para que nunca
        /// desborde hacia los bits adyacentes.
        std::uint32_t ganancia_acomulada_bits : 11;
    };

    static_assert(sizeof(EstadoArbitro) == 4,
                  "EstadoArbitro debe ocupar exactamente 32 bits");
    static_assert(std::is_trivially_copyable_v<EstadoArbitro>,
                  "EstadoArbitro debe poder copiarse con memcpy");

    /// Máximo de bloques que caben en `ganancia_acomulada_bits` (11 bits).
    inline constexpr std::uint32_t kMaxGananciaAcomuladaBits = 2047;

    /// Tamaño del bloque de cuantización de la ganancia, en céntimos.
    inline constexpr std::int64_t kCentimosPorBloqueGanancia = 20;

    /// Incremento en bloques de la ganancia acumulada al asignar una plaza.
    ///
    /// Redondea al bloque más cercano (mitad hacia arriba):
    ///     ΔG = floor((R + 10) / 20)
    /// con `R` la retribución de la plaza en céntimos. El resultado ya viene
    /// acotado a `kMaxGananciaAcomuladaBits`: cualquier `R` que produzca 2047
    /// bloques o más satura igual sea cual sea la ganancia previa, así que el
    /// tope evita el desbordamiento de `R + 10` sin cambiar el resultado.
    ///
    /// @pre `retribucion_centimos >= 0`.
    inline std::uint32_t
    incremento_ganancia_bits(std::int64_t retribucion_centimos) noexcept
    {
        assert(retribucion_centimos >= 0 &&
               "la retribucion de una plaza no puede ser negativa");
        if (retribucion_centimos <= 0)
        {
            return 0;
        }

        // (R + 10) / 20 >= 2047  <=>  R >= 2047 * 20 - 10 = 40 930.
        constexpr std::int64_t kUmbralSaturacion =
            static_cast<std::int64_t>(kMaxGananciaAcomuladaBits) *
                kCentimosPorBloqueGanancia -
            10;
        if (retribucion_centimos >= kUmbralSaturacion)
        {
            return kMaxGananciaAcomuladaBits;
        }

        return static_cast<std::uint32_t>(
            (retribucion_centimos + 10) / kCentimosPorBloqueGanancia);
    }

    /// Suma `incremento` a la ganancia acumulada con saturación a 2047.
    ///
    /// La suma se hace en 64 bits y se recorta antes de escribir el campo de
    /// 11 bits: así nunca desborda hacia `sede_id` ni `minuto_liberacion`.
    inline std::uint32_t
    sumar_ganancia_bits(std::uint32_t actual,
                        std::uint32_t incremento) noexcept
    {
        assert(actual <= kMaxGananciaAcomuladaBits &&
               "la ganancia actual debe caber en 11 bits");
        const std::uint64_t suma = static_cast<std::uint64_t>(actual) +
                                   static_cast<std::uint64_t>(incremento);
        if (suma >= kMaxGananciaAcomuladaBits)
        {
            return kMaxGananciaAcomuladaBits;
        }
        return static_cast<std::uint32_t>(suma);
    }

    /// Ganancia acumulada resultante de asignar una plaza, sin modificar el
    /// árbitro.
    ///
    /// Suma el incremento en bloques de `retribucion_centimos` con saturación a
    /// 2047. Se usa tanto en la transición que escribe el estado como en el
    /// cálculo de la penalización de equidad, para que ambos coincidan siempre.
    inline std::uint32_t
    ganancia_resultante_bits(std::uint32_t actual,
                             std::int64_t retribucion_centimos) noexcept
    {
        return sumar_ganancia_bits(actual,
                                   incremento_ganancia_bits(retribucion_centimos));
    }

    /// Acumula en `arbitro` la ganancia de una plaza de retribución `R`.
    ///
    /// Equivale a:
    ///     G_nuevo = min(2047, G_anterior + floor((R + 10) / 20))
    /// y no toca `sede_id` ni `minuto_liberacion`.
    inline void acumular_ganancia_bits(EstadoArbitro &arbitro,
                                       std::int64_t retribucion_centimos) noexcept
    {
        arbitro.ganancia_acomulada_bits =
            ganancia_resultante_bits(arbitro.ganancia_acomulada_bits,
                                     retribucion_centimos);
    }

    /// Estado físico de capacidad máxima: 600 árbitros * 4 B = 2400 B.
    ///
    /// Es la única información dinámica que necesita la búsqueda. Cada árbitro
    /// ocupa 4 B, de modo que 16 árbitros caben exactamente en una línea de
    /// caché de 64 B y el estado completo ocupa 37 líneas y media (38 líneas).
    ///
    /// Este tipo es la vista de **capacidad máxima** (construir el estado inicial,
    /// depurar, tests). El almacenamiento de los nodos de búsqueda lo hace
    /// `algorithms::Arena`, que reserva solo `4 * n_arbitros` bytes por nodo y
    /// nunca toca `[n_arbitros, kMaxArbitros)`.
    struct Estado
    {
        /// Un registro por árbitro, indexado por su id.
        std::array<EstadoArbitro, kMaxArbitros> arbitros{};
    };

    static_assert(sizeof(Estado) == 2400,
                  "Estado debe ocupar exactamente 2400 B");
    static_assert(std::is_trivially_copyable_v<Estado>,
                  "Estado debe poder copiarse con memcpy");

} // namespace referee_scheduler::algorithms
