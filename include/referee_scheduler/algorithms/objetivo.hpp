// Función de coste de la búsqueda, en céntimos enteros y por minimización:
// cuánto cuesta asignar una plaza a un árbitro y cuánto cuesta dejarla vacía.
//
// Hay tres variantes:
//  - `Tiempo` (implementada y por defecto): cobra el tiempo consumido (viaje,
//    espera y ajuste del retorno a casa) más un épsilon por asignación, y la
//    retribución perdida al abandonar una plaza secundaria.
//  - `EquidadAcomulativa` (implementada): igual que `Tiempo` más la penalización
//    parabólica marginal Delta P al asignar plazas, calculada desde la ganancia
//    acumulada cuantizada del estado (ver `equidad_acomulativa.hpp`).
//  - `EquidadMedia` (pendiente de diseño e implementación): hueco reservado para
//    la otra fórmula de equidad.
//
// Toda variante debe respetar las mismas invariantes para que Dijkstra siga
// siendo aplicable:
//  - el coste de cada arista es >= 0;
//  - el coste de cada asignación es >= epsilon, de modo que las claves de la
//    lista abierta nunca disminuyen;
//  - el coste solo depende del `EstadoArbitro` actual y de la plaza, nunca de
//    historial que el estado no guarde.
//
// Es header-only, sin memoria dinámica, y no depende de `domain::Estado`.

#pragma once

#include <cassert>
#include <cmath>
#include <cstdint>
#include <optional>
#include <string_view>

#include "referee_scheduler/algorithms/equidad_acomulativa.hpp"
#include "referee_scheduler/algorithms/estado.hpp"
#include "referee_scheduler/domain/plaza.hpp"

namespace referee_scheduler::algorithms
{

    /// Variante de la función objetivo.
    ///
    /// `Tiempo` es la fórmula base. `EquidadMedia` es un hueco reservado para la
    /// otra fórmula de equidad (todavía no implementada); `EquidadAcomulativa`
    /// añade la penalización parabólica sobre la ganancia acumulada.
    enum class VarianteObjetivo
    {
        /// Fórmula actual: tiempo consumido + retribución perdida.
        Tiempo,

        /// Fórmula de equidad por media, pendiente de diseño e implementación.
        EquidadMedia,

        /// Fórmula de equidad acumulativa: tiempo + penalización parabólica Delta P.
        EquidadAcomulativa,
    };

    /// ¿Está implementada la variante?
    ///
    /// La comprobación se hace en la frontera de la API (`resolver_instancia`
    /// y `buscar_dijkstra`); así el despachador de coste nunca ejecuta una
    /// fórmula pendiente.
    inline constexpr bool variante_disponible(VarianteObjetivo variante) noexcept
    {
        switch (variante)
        {
        case VarianteObjetivo::Tiempo:
        case VarianteObjetivo::EquidadAcomulativa:
            return true;
        case VarianteObjetivo::EquidadMedia:
            // TODO(equidad-media): devolver true al implementar la fórmula.
            return false;
        }
        return false;
    }

    /// Nombre estable de la variante para el CLI y los mensajes de error.
    inline constexpr std::string_view
    nombre_variante(VarianteObjetivo variante) noexcept
    {
        switch (variante)
        {
        case VarianteObjetivo::Tiempo:
            return "tiempo";
        case VarianteObjetivo::EquidadMedia:
            return "equidad-media";
        case VarianteObjetivo::EquidadAcomulativa:
            return "equidad-acomulativa";
        }
        return "desconocida";
    }

    /// Traduce el nombre que llega del CLI a la variante correspondiente.
    ///
    /// @return La variante, o `std::nullopt` si el texto no es un nombre válido.
    inline std::optional<VarianteObjetivo>
    variante_desde_texto(std::string_view texto) noexcept
    {
        if (texto == "tiempo")
        {
            return VarianteObjetivo::Tiempo;
        }
        if (texto == "equidad-media")
        {
            return VarianteObjetivo::EquidadMedia;
        }
        if (texto == "equidad-acomulativa")
        {
            return VarianteObjetivo::EquidadAcomulativa;
        }
        return std::nullopt;
    }

    /// Céntimos que se cobran por cada minuto de tiempo consumido.
    ///
    /// 14 céntimos/minuto equivalen a 8,4 €/hora, el valor acordado para
    /// aproximar un coste de 8 €/hora trabajada.
    inline constexpr std::int64_t kCentimosPorMinuto = 14;

    /// Coste simbólico que se suma a toda asignación.
    ///
    /// Garantiza que cualquier transición cueste al menos 1 céntimo: así la
    /// ruta siempre "se encarece" al avanzar y no aparecen mesetas de coste 0
    /// que rompan el orden de exploración de Dijkstra.
    inline constexpr std::int64_t kEpsilonCentimos = 1;

    /// Parámetros ajustables de la función objetivo.
    ///
    /// Los valores por defecto son los de producción; los tests y los futuros
    /// experimentos pueden variarlos sin tocar el resto del código.
    struct ParametrosObjetivo
    {
        /// Variante que se aplica en esta ejecución.
        VarianteObjetivo variante = VarianteObjetivo::Tiempo;

        /// Coste de un minuto de viaje o de espera (variante `Tiempo`).
        std::int64_t centimos_por_minuto = kCentimosPorMinuto;

        /// Coste fijo que se suma a cada asignación (variante `Tiempo`).
        std::int64_t epsilon_centimos = kEpsilonCentimos;
    };

    /// Convierte euros a céntimos enteros.
    ///
    /// Toda la función objetivo trabaja en céntimos para que las sumas y las
    /// comparaciones sean exactas (`int64_t`), sin errores de coma flotante.
    /// Se redondea al céntimo más cercano y se espera llamar una sola vez por
    /// plaza (idealmente al cargar la instancia).
    inline std::int64_t a_centimos(double euros) noexcept
    {
        return static_cast<std::int64_t>(std::llround(euros * 100.0));
    }

    /// Coste de asignar una plaza con la variante `Tiempo`.
    ///
    /// El coste representa únicamente tiempo consumido: el dinero de la plaza
    /// no se suma aquí (se penaliza solo cuando la plaza queda vacía).
    ///
    /// Hay dos regímenes, distinguidos por la sede que guarda el estado:
    ///
    /// **1. El árbitro está en su domicilio** (`arbitro.sede_id == domicilio`).
    /// Es el estado inicial: todavía no ha salido de casa. Entonces
    /// `arbitro.minuto_liberacion` es el primer minuto en que puede **arbitrar**
    /// (`primer_inicio`), no la hora a la que puede salir: puede salir antes
    /// para llegar a tiempo, por mucho que tarde el viaje. Lo único que no
    /// puede es empezar un partido antes de estar disponible:
    ///
    ///     factible = minuto_inicio_plaza >= arbitro.minuto_liberacion
    ///     coste    = epsilon + tiempo_viaje * k + (retorno_nuevo - 0) * k
    ///
    /// No hay espera: sale de casa en `minuto_inicio_plaza - tiempo_viaje` y
    /// llega justo al inicio. Esa salida puede ser anterior a
    /// `minuto_liberacion`. El viaje se cobra igual, porque es tiempo
    /// consumido. `retorno_anterior` debe valer `d(domicilio, domicilio) = 0`.
    ///
    /// **2. El árbitro ya ha arbitrado** (`sede_id != domicilio`): está en una
    /// sede y `minuto_liberacion` es la hora a la que queda libre allí, así que
    /// el desplazamiento empieza en ese minuto:
    ///
    ///     llegada  = arbitro.minuto_liberacion + tiempo_viaje
    ///     espera   = minuto_inicio_plaza - llegada
    ///     coste    = epsilon + (tiempo_viaje + espera) * k
    ///                        + (retorno_nuevo - retorno_anterior) * k
    ///
    /// La espera aquí es tiempo muerto (ya no está en casa) y se cobra entera.
    ///
    /// En los dos regímenes el último término es el **ajuste del viaje de
    /// retorno**: se cobra la diferencia entre volver a casa desde la nueva sede
    /// y volver desde la sede anterior. Así cada transición asume que la jornada
    /// termina ahí y, al encadenar asignaciones, los ajustes se compensan entre
    /// sí: la suma telescópica deja al final un único viaje de vuelta a casa
    /// desde la última sede. Puede ser negativo (la nueva sede está más cerca de
    /// casa), pero con una matriz de distancias métrica el total de la
    /// transición nunca baja de `epsilon_centimos`, así que no hay aristas de
    /// coste negativo y Dijkstra sigue siendo aplicable.
    ///
    /// Que `sede_id == domicilio` signifique "estado inicial" es válido porque
    /// los partidos nunca se juegan en un domicilio: la fase 3 exige que las
    /// sedes de partido y los domicilios sean ubicaciones distintas. Después de
    /// cualquier asignación el árbitro está en la sede del partido, nunca en su
    /// casa, así que no hay ambigüedad y no hace falta guardar historial.
    ///
    /// @param parametros          Pesos de tiempo y épsilon.
    /// @param arbitro             Sede actual y minuto en que queda libre.
    /// @param domicilio           Índice compacto del domicilio del árbitro.
    /// @param minuto_inicio_plaza Minuto del día en que arranca el partido.
    /// @param tiempo_viaje        d(sede_actual, sede_plaza), de la matriz.
    /// @param retorno_nuevo       d(sede_plaza, domicilio), de la matriz.
    /// @param retorno_anterior    d(sede_actual, domicilio), de la matriz.
    ///
    /// @return Coste en céntimos, o `std::nullopt` si la transición no es
    ///         factible: en el primer caso, si el partido empieza antes de que
    ///         el árbitro esté disponible; en el segundo, si llega tarde
    ///         (`llegada > minuto_inicio_plaza`). El generador de hijos no debe
    ///         crear esos hijos.
    inline std::optional<std::int64_t> coste_asignar_tiempo(
        const ParametrosObjetivo &parametros,
        const EstadoArbitro &arbitro,
        int domicilio,
        int minuto_inicio_plaza,
        int tiempo_viaje,
        int retorno_nuevo,
        int retorno_anterior) noexcept
    {
        // Los minutos de viaje vienen de la matriz de distancias y
        // no pueden ser negativos; un valor así sería un fallo de programación.
        assert(tiempo_viaje >= 0 && "los minutos de viaje no pueden ser negativos");
        assert(retorno_nuevo >= 0 && "los minutos de retorno no pueden ser negativos");
        assert(retorno_anterior >= 0 && "los minutos de retorno no pueden ser negativos");
        assert(domicilio >= 0 && "el domicilio debe ser valido");
        assert(parametros.centimos_por_minuto >= 0 && "k no puede ser negativo");
        assert(parametros.epsilon_centimos >= 0 && "el epsilon no puede ser negativo");

        // Solo el estado inicial tiene la sede del domicilio: los partidos nunca
        // se juegan en una casa (la fase 3 lo garantiza con un assert).
        const bool en_domicilio =
            arbitro.sede_id == static_cast<std::uint32_t>(domicilio);

        const std::int64_t k = parametros.centimos_por_minuto;

        // El ajuste de retorno es el mismo en los dos regímenes.
        const std::int64_t ajuste_retorno =
            (static_cast<std::int64_t>(retorno_nuevo) - retorno_anterior) * k;

        if (en_domicilio)
        {
            // Todavía no ha salido de casa: `minuto_liberacion` es el primer
            // minuto en que puede arbitrar, no el de salida. Puede salir antes
            // para llegar a tiempo, así que el viaje no limita la factibilidad.
            if (minuto_inicio_plaza < static_cast<int>(arbitro.minuto_liberacion))
            {
                return std::nullopt;
            }

            // Sale de casa en `inicio - viaje` y llega justo: no hay espera que
            // cobrar. El viaje sí, porque es tiempo consumido.
            const std::int64_t coste_viaje =
                static_cast<std::int64_t>(tiempo_viaje) * k;
            return parametros.epsilon_centimos + coste_viaje + ajuste_retorno;
        }

        // Ya ha arbitrado: está en una sede y el viaje empieza cuando queda
        // libre. Llegar después del inicio es infactible.
        const int minuto_llegada =
            static_cast<int>(arbitro.minuto_liberacion) + tiempo_viaje;
        if (minuto_llegada > minuto_inicio_plaza)
        {
            return std::nullopt;
        }

        // Ya no está en casa: la espera hasta el inicio es tiempo muerto y se
        // cobra entera. Con una matriz métrica el total nunca baja del épsilon.
        const std::int64_t espera =
            static_cast<std::int64_t>(minuto_inicio_plaza - minuto_llegada);
        const std::int64_t coste_tiempo =
            (static_cast<std::int64_t>(tiempo_viaje) + espera) * k;

        return parametros.epsilon_centimos + coste_tiempo + ajuste_retorno;
    }

    /// Coste de asignar una plaza con la variante `EquidadMedia`.
    ///
    /// TODO(equidad-media): fórmula pendiente de diseño e implementación. Se
    /// deja el punto de extensión para que el despachador y los tests ya
    /// distingan las variantes. La variante se valida antes de arrancar la
    /// búsqueda (`variante_disponible`), así que esta función no debería
    /// ejecutarse nunca mientras siga pendiente.
    inline std::optional<std::int64_t> coste_asignar_equidad_media(
        const ParametrosObjetivo &,
        const EstadoArbitro &,
        int,
        int,
        int,
        int,
        int,
        std::int64_t,
        double) noexcept
    {
        assert(false && "la variante equidad-media aun no esta implementada");
        return std::nullopt;
    }

    /// Coste de asignar una plaza con la variante `EquidadAcomulativa`.
    ///
    /// Es el coste de `Tiempo` (viaje, espera, ajuste telescópico de retorno y
    /// épsilon; con el primer partido desde casa en su régimen propio) más la
    /// penalización parabólica marginal `Delta P` de la asignación, en céntimos
    /// enteros:
    ///
    ///     Delta P = floor(beta * (G_posterior^2 - G_previa^2))
    ///
    /// donde `G_previa` y `G_posterior` se reconstruyen en céntimos desde los
    /// 11 bits de `ganancia_acomulada_bits` (antes y después de esta plaza, con
    /// redondeo a bloques de 20 céntimos y saturación a 2047) mediante
    /// `penalizacion_equidad_centimos`. Si la transición base es infactible,
    /// devuelve `std::nullopt` igual que `Tiempo`.
    ///
    /// Como `G_posterior >= G_previa`, `Delta P >= 0` y el coste de la arista
    /// sigue siendo `>= epsilon`.
    ///
    /// @param retribucion_centimos Retribución de la plaza asignada, en céntimos.
    /// @param beta Constante de equidad de la jornada (`InstanciaDia::beta`).
    inline std::optional<std::int64_t> coste_asignar_equidad_acomulativa(
        const ParametrosObjetivo &parametros,
        const EstadoArbitro &arbitro,
        int domicilio,
        int minuto_inicio_plaza,
        int tiempo_viaje,
        int retorno_nuevo,
        int retorno_anterior,
        std::int64_t retribucion_centimos,
        double beta) noexcept
    {
        const std::optional<std::int64_t> coste_base = coste_asignar_tiempo(
            parametros, arbitro, domicilio, minuto_inicio_plaza, tiempo_viaje,
            retorno_nuevo, retorno_anterior);
        if (!coste_base)
        {
            return std::nullopt;
        }

        const std::int64_t penalizacion =
            penalizacion_equidad_centimos(arbitro, retribucion_centimos, beta);
        return *coste_base + penalizacion;
    }

    /// Coste de asignar una plaza, según la variante elegida.
    ///
    /// Es el punto de entrada que usa el generador de hijos. La variante se
    /// valida antes de arrancar la búsqueda (`variante_disponible`); si se
    /// solicitara una pendiente, el despachador caería en el stub.
    ///
    /// @param parametros          Pesos y variante de la función objetivo.
    /// @param arbitro             Sede actual y minuto en que queda libre.
    /// @param domicilio           Índice compacto del domicilio del árbitro.
    /// @param minuto_inicio_plaza Minuto del día en que arranca el partido.
    /// @param tiempo_viaje        d(sede_actual, sede_plaza), de la matriz.
    /// @param retorno_nuevo       d(sede_plaza, domicilio), de la matriz.
    /// @param retorno_anterior    d(sede_actual, domicilio), de la matriz.
    /// @param retribucion_centimos Retribución de la plaza, en céntimos (solo la
    ///                             usa `EquidadAcomulativa`).
    /// @param beta                Constante de equidad de la jornada (solo la
    ///                             usa `EquidadAcomulativa`).
    ///
    /// @return Coste en céntimos o `std::nullopt` si la transición no es
    ///         factible.
    inline std::optional<std::int64_t> coste_asignar(
        const ParametrosObjetivo &parametros,
        const EstadoArbitro &arbitro,
        int domicilio,
        int minuto_inicio_plaza,
        int tiempo_viaje,
        int retorno_nuevo,
        int retorno_anterior,
        std::int64_t retribucion_centimos,
        double beta) noexcept
    {
        switch (parametros.variante)
        {
        case VarianteObjetivo::Tiempo:
            return coste_asignar_tiempo(parametros, arbitro, domicilio,
                                        minuto_inicio_plaza, tiempo_viaje,
                                        retorno_nuevo, retorno_anterior);
        case VarianteObjetivo::EquidadMedia:
            return coste_asignar_equidad_media(
                parametros, arbitro, domicilio, minuto_inicio_plaza,
                tiempo_viaje, retorno_nuevo, retorno_anterior,
                retribucion_centimos, beta);
        case VarianteObjetivo::EquidadAcomulativa:
            return coste_asignar_equidad_acomulativa(
                parametros, arbitro, domicilio, minuto_inicio_plaza,
                tiempo_viaje, retorno_nuevo, retorno_anterior,
                retribucion_centimos, beta);
        }
        return std::nullopt;
    }

    /// Coste de dejar una plaza sin cubrir con la variante `Tiempo`.
    ///
    /// Una plaza principal no puede quedarse vacía: devuelve `std::nullopt`
    /// para que el generador de hijos ni siquiera cree esa rama. Cualquier
    /// otro rol sí puede abandonarse, y su coste es la retribución íntegra
    /// que se pierde (ya convertida a céntimos enteros).
    ///
    /// No se suma épsilon: la retribución perdida ya es un coste positivo y
    /// el épsilon existe solo para garantizar avance en las asignaciones.
    inline std::optional<std::int64_t> coste_dejar_vacia_tiempo(
        domain::Rol rol,
        std::int64_t retribucion_centimos) noexcept
    {
        if (rol == domain::Rol::Principal)
        {
            return std::nullopt;
        }

        assert(retribucion_centimos >= 0 && "la retribucion no puede ser negativa");
        return retribucion_centimos;
    }

    /// Coste de dejar una plaza sin cubrir con la variante `EquidadMedia`.
    ///
    /// TODO(equidad-media): fórmula pendiente de diseño e implementación. Debe
    /// mantener la prohibición de abandonar una plaza principal y la
    /// invariante de coste no negativo.
    inline std::optional<std::int64_t> coste_dejar_vacia_equidad_media(
        const ParametrosObjetivo &,
        domain::Rol,
        std::int64_t) noexcept
    {
        assert(false && "la variante equidad-media aun no esta implementada");
        return std::nullopt;
    }

    /// Coste de dejar una plaza sin cubrir con la variante `EquidadAcomulativa`.
    ///
    /// Dejar vacía una plaza no asigna a ningún árbitro, así que no modifica
    /// ningún estado y no genera penalización (`Delta P = 0`). El coste es
    /// exactamente el de `Tiempo`: prohibido para una principal (`nullopt`) y
    /// la retribución íntegra `R` para una secundaria.
    inline std::optional<std::int64_t>
    coste_dejar_vacia_equidad_acomulativa(
        const ParametrosObjetivo &,
        domain::Rol rol,
        std::int64_t retribucion_centimos) noexcept
    {
        return coste_dejar_vacia_tiempo(rol, retribucion_centimos);
    }

    /// Coste de dejar una plaza sin cubrir, según la variante elegida.
    ///
    /// Para `Tiempo` y `EquidadAcomulativa` una plaza principal devuelve
    /// `nullopt` y cualquier otra paga su retribución `R` (sin `Delta P` porque
    /// no cambia ningún estado). Las variantes futuras pueden cambiar la
    /// fórmula, pero deben mantener la prohibición de dejar vacía una
    /// principal.
    inline std::optional<std::int64_t> coste_dejar_vacia(
        const ParametrosObjetivo &parametros,
        domain::Rol rol,
        std::int64_t retribucion_centimos) noexcept
    {
        switch (parametros.variante)
        {
        case VarianteObjetivo::Tiempo:
            return coste_dejar_vacia_tiempo(rol, retribucion_centimos);
        case VarianteObjetivo::EquidadMedia:
            return coste_dejar_vacia_equidad_media(parametros, rol,
                                                   retribucion_centimos);
        case VarianteObjetivo::EquidadAcomulativa:
            return coste_dejar_vacia_equidad_acomulativa(
                parametros, rol, retribucion_centimos);
        }
        return std::nullopt;
    }

} // namespace referee_scheduler::algorithms
