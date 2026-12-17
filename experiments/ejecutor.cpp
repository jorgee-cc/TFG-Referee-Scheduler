// Ejecutor de una única ejecución experimental (un escenario y una variante).
//
// Es una herramienta aparte del programa principal: genera una instancia
// sintética controlada, construye los datos estáticos con las fases 1-5 reales
// y llama a `buscar_dijkstra` con la variante indicada. No modifica el buscador
// ni depende de OSRM, del cargador JSON ni de la red.
//
// Cada proceso ejecuta exactamente un trabajo para que el tiempo de pared y el
// pico de RSS (`getrusage`) sean atribuibles a esa ejecución. La salida son dos
// CSV: una fila con las métricas de la jornada y una fila por árbitro
// disponible (incluidos los que no trabajan, para poder medir participación).

#include <algorithm>
#include <array>
#include <cctype>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <ctime>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <limits>
#include <map>
#include <random>
#include <span>
#include <sstream>
#include <stdexcept>
#include <string>
#include <sys/resource.h>
#include <unordered_map>
#include <utility>
#include <vector>

#include "referee_scheduler/algorithms/arena.hpp"
#include "referee_scheduler/algorithms/busqueda.hpp"
#include "referee_scheduler/algorithms/construir_instancia.hpp"
#include "referee_scheduler/algorithms/instancia_dia.hpp"
#include "referee_scheduler/algorithms/metricas.hpp"
#include "referee_scheduler/algorithms/objetivo.hpp"
#include "referee_scheduler/algorithms/proveedor_distancias.hpp"
#include "referee_scheduler/domain/instancia.hpp"

namespace rs = referee_scheduler;
namespace alg = referee_scheduler::algorithms;
namespace dom = referee_scheduler::domain;

namespace
{

    /// Especificación de una ejecución, leída de un fichero `clave=valor`.
    struct Spec
    {
        std::string scenario_id;
        std::string suite;
        std::string variant = "tiempo";
        std::string geography = "compact";
        std::string temporal = "overlap";
        std::string pay = "homogeneous";
        std::string constraints = "none";
        std::string base_geo = "compact";
        std::uint64_t seed = 1;
        int repeat = 0;
        int n_refs = 4;
        int n_matches = 2;
        int far_count = 0;
        double far_distance = 0.0;
        std::size_t max_nodes = 500'000;
    };

    std::string recortar(std::string s)
    {
        const auto no_espacio = [](unsigned char c) { return !std::isspace(c); };
        s.erase(s.begin(), std::find_if(s.begin(), s.end(), no_espacio));
        s.erase(std::find_if(s.rbegin(), s.rend(), no_espacio).base(), s.end());
        return s;
    }

    std::map<std::string, std::string> leer_clave_valor(const std::string &ruta)
    {
        std::ifstream in(ruta);
        if (!in)
        {
            throw std::runtime_error("no se puede abrir la especificacion: " + ruta);
        }
        std::map<std::string, std::string> valores;
        std::string linea;
        while (std::getline(in, linea))
        {
            const std::size_t pos = linea.find('=');
            if (pos == std::string::npos)
            {
                continue;
            }
            valores[recortar(linea.substr(0, pos))] = recortar(linea.substr(pos + 1));
        }
        return valores;
    }

    Spec leer_spec(const std::string &ruta)
    {
        const auto v = leer_clave_valor(ruta);
        const auto requerido = [&](const std::string &k) -> const std::string & {
            const auto it = v.find(k);
            if (it == v.end())
            {
                throw std::runtime_error("falta la clave: " + k);
            }
            return it->second;
        };
        const auto opcional = [&](const std::string &k, const std::string &def) {
            const auto it = v.find(k);
            return it == v.end() ? def : it->second;
        };
        Spec s;
        s.scenario_id = requerido("scenario_id");
        s.suite = opcional("suite", "sin_suite");
        s.variant = opcional("variant", "tiempo");
        s.geography = opcional("geography", "compact");
        s.temporal = opcional("temporal", "overlap");
        s.pay = opcional("pay", "homogeneous");
        s.constraints = opcional("constraints", "none");
        s.base_geo = opcional("base_geo", "compact");
        s.seed = std::stoull(requerido("seed"));
        s.repeat = std::stoi(opcional("repeat", "0"));
        s.n_refs = std::stoi(requerido("n_refs"));
        s.n_matches = std::stoi(requerido("n_matches"));
        s.far_count = std::stoi(opcional("far_count", "0"));
        s.far_distance = std::stod(opcional("far_distance", "0"));
        s.max_nodes = static_cast<std::size_t>(std::stoull(requerido("max_nodes")));
        return s;
    }

    /// Punto en un plano sintético medido en minutos de viaje.
    struct Punto
    {
        double x = 0.0;
        double y = 0.0;
    };

    constexpr double kDosPi = 6.28318530717958647692;

    /// Mezcla de enteros (splitmix64) para derivar flujos aleatorios
    /// independientes a partir de una semilla y una etiqueta.
    std::uint64_t mezclar64(std::uint64_t x)
    {
        x += 0x9e3779b97f4a7c15ULL;
        x = (x ^ (x >> 30)) * 0xbf58476d1ce4e5b9ULL;
        x = (x ^ (x >> 27)) * 0x94d049bb133111ebULL;
        return x ^ (x >> 31);
    }

    std::uint64_t semilla_stream(std::uint64_t base, std::uint64_t etiqueta,
                                 std::uint64_t aux = 0)
    {
        return mezclar64(base ^ mezclar64(etiqueta + 0x9e3779b97f4a7c15ULL * (aux + 1)));
    }

    /// Código estable de una geografía para no depender de `std::hash`.
    std::uint64_t codigo_texto(const std::string &texto)
    {
        std::uint64_t h = 1469598103934665603ULL;
        for (const unsigned char c : texto)
        {
            h ^= c;
            h *= 1099511628211ULL;
        }
        return h;
    }

    double uniforme(std::mt19937_64 &rng, double a, double b)
    {
        std::uniform_real_distribution<double> d(a, b);
        return d(rng);
    }

    int uniforme_entero(std::mt19937_64 &rng, int a, int b)
    {
        std::uniform_int_distribution<int> d(a, b);
        return d(rng);
    }

    /// Punto uniforme en un disco de radio `radio` centrado en `centro`.
    Punto punto_disco(std::mt19937_64 &rng, Punto centro, double radio)
    {
        const double angulo = uniforme(rng, 0.0, kDosPi);
        const double r = radio * std::sqrt(uniforme(rng, 0.0, 1.0));
        return {centro.x + r * std::cos(angulo), centro.y + r * std::sin(angulo)};
    }

    /// Convierte coordenadas sintéticas (minutos) a latitud/longitud.
    ///
    /// El proveedor deshace el factor 0,01: la diferencia en grados multiplicada
    /// por 100 vuelve a dar la distancia en minutos del plano. Así las sedes
    /// tienen coordenadas no nulas y realistas sin depender de una proyección.
    double latitud_de(double y) { return 40.0 + y * 0.01; }
    double longitud_de(double x) { return -3.0 + x * 0.01; }

    /// Domingo ficticio de la instancia: 13 de junio de 2026, medianoche local.
    std::time_t inicio_dia()
    {
        std::tm tm{};
        tm.tm_year = 2026 - 1900;
        tm.tm_mon = 6 - 1;
        tm.tm_mday = 13;
        tm.tm_hour = 0;
        tm.tm_min = 0;
        tm.tm_sec = 0;
        tm.tm_isdst = -1;
        const std::time_t t = std::mktime(&tm);
        if (t == static_cast<std::time_t>(-1))
        {
            throw std::runtime_error("mktime fallo al construir la fecha sintetica");
        }
        return t;
    }

    std::time_t minuto_a_epoch(std::time_t t0, int minuto)
    {
        return t0 + static_cast<std::time_t>(minuto) * 60;
    }

    /// Proveedor de distancias sintético y métrico.
    ///
    /// La distancia entre dos puntos es la euclídea en minutos, redondeada
    /// hacia arriba y con mínimo 1 entre ubicaciones distintas (igual que hace
    /// la fase 3 con OSRM). Es simétrica y determinista.
    class ProveedorSintetico final : public alg::ProveedorDistancias
    {
    public:
        std::vector<alg::Minutos>
        matriz_minutos(std::span<const alg::Coordenada> coordenadas) override
        {
            const std::size_t n = coordenadas.size();
            std::vector<alg::Minutos> m(n * n, 0);
            for (std::size_t i = 0; i < n; ++i)
            {
                for (std::size_t j = 0; j < n; ++j)
                {
                    if (i == j)
                    {
                        continue;
                    }
                    const double dx = (coordenadas[i].longitud - coordenadas[j].longitud) * 100.0;
                    const double dy = (coordenadas[i].latitud - coordenadas[j].latitud) * 100.0;
                    int minutos = static_cast<int>(std::ceil(std::hypot(dx, dy) - 1e-9));
                    minutos = std::max(minutos, static_cast<int>(alg::kMinutosViajeMinimo));
                    m[i * n + j] = static_cast<alg::Minutos>(minutos);
                }
            }
            return m;
        }
    };

    /// Salida del generador: instancia y metadatos de los domicilios.
    struct InstanciaGenerada
    {
        dom::Instancia instancia;
        std::vector<int> distancia_control_redondeada;
        std::vector<double> distancia_control_exacta;
        std::vector<char> es_lejano;
    };

    /// Construye una instancia de una sola jornada con una solución factible
    /// garantizada por construcción.
    ///
    /// Los partidos se agrupan en rondas. En cada ronda hay como mucho
    /// `wave = min(n_refs, n_matches)` partidos simultáneos y el árbitro `pos`
    /// (0..wave-1) es el "ancla" del partido `pos` de esa ronda. Las anclas
    /// tienen nivel suficiente, disponibilidad completa y ningún veto; los
    /// desplazamientos entre rondas caben en el hueco planificado. Por tanto,
    /// cubrir todas las plazas principales siempre es factible. Los demás
    /// árbitros y las plazas secundarias aportan la combinatoria y la equidad.
    InstanciaGenerada generar_instancia(const Spec &s)
    {
        if (s.n_refs <= 0 || s.n_matches <= 0)
        {
            throw std::runtime_error("n_refs y n_matches deben ser positivos");
        }
        if (s.n_refs > static_cast<int>(alg::kMaxArbitros))
        {
            throw std::runtime_error("demasiados arbitros para el estado empaquetado");
        }
        if (s.far_count < 0 || s.far_count > s.n_refs)
        {
            throw std::runtime_error("far_count fuera de rango");
        }

        // Cada componente tiene su propio flujo aleatorio derivado de la
        // semilla. Así, en el experimento de distancia, cambiar solo la
        // distancia o el número de lejanos deja intactos las sedes, el horario,
        // los pagos, los demás domicilios y el calendario: el control pareado
        // difiere únicamente en los domicilios lejanos que toca.
        const std::uint64_t cod_geo = codigo_texto(s.geography);
        const std::uint64_t cod_base = codigo_texto(s.base_geo);
        const std::time_t t0 = inicio_dia();

        InstanciaGenerada g;
        dom::Instancia &inst = g.instancia;
        const int R = s.n_refs;
        const int M = s.n_matches;
        const int wave = std::min(R, M);

        // --- Ubicaciones de los partidos ---
        std::mt19937_64 rng_sedes(semilla_stream(s.seed, 1, cod_geo ^ mezclar64(cod_base)));
        std::vector<Punto> sedes_partido(M);
        if (s.geography == "compact")
        {
            for (int i = 0; i < M; ++i)
                sedes_partido[i] = punto_disco(rng_sedes, {0.0, 0.0}, 2.0);
        }
        else if (s.geography == "dispersed")
        {
            for (int i = 0; i < M; ++i)
                sedes_partido[i] = punto_disco(rng_sedes, {0.0, 0.0}, 12.0);
        }
        else if (s.geography == "polarized")
        {
            for (int i = 0; i < M; ++i)
            {
                const Punto centro = (i % 2 == 0) ? Punto{-16.0, 0.0} : Punto{16.0, 0.0};
                sedes_partido[i] = punto_disco(rng_sedes, centro, 2.0);
            }
        }
        else if (s.geography == "inverted")
        {
            for (int i = 0; i < M; ++i)
                sedes_partido[i] = punto_disco(rng_sedes, {0.0, 0.0}, 2.0);
        }
        else if (s.geography == "corridor")
        {
            if (M == 1)
            {
                sedes_partido[0] = {0.0, 0.0};
            }
            else
            {
                for (int i = 0; i < M; ++i)
                    sedes_partido[i] = {50.0 * static_cast<double>(i) / (M - 1), 0.0};
            }
        }
        else if (s.geography == "gradient")
        {
            const double radio_sedes = (s.base_geo == "dispersed") ? 10.0 : 1.5;
            for (int i = 0; i < M; ++i)
                sedes_partido[i] = punto_disco(rng_sedes, {0.0, 0.0}, radio_sedes);
        }
        else
        {
            throw std::runtime_error("geografia desconocida: " + s.geography);
        }

        // --- Domicilios de los árbitros, con un flujo independiente por índice ---
        std::vector<Punto> domicilios(R);
        g.es_lejano.assign(R, 0);
        const double radio_cerca = (s.base_geo == "dispersed") ? 10.0 : 2.0;
        for (int i = 0; i < R; ++i)
        {
            std::mt19937_64 rng_casa(
                semilla_stream(s.seed, 2, (static_cast<std::uint64_t>(i) << 32) ^
                                               cod_geo ^ mezclar64(cod_base)));
            if (s.geography == "compact")
            {
                domicilios[i] = punto_disco(rng_casa, {0.0, 0.0}, 2.5);
            }
            else if (s.geography == "dispersed")
            {
                domicilios[i] = punto_disco(rng_casa, {0.0, 0.0}, 14.0);
            }
            else if (s.geography == "polarized")
            {
                const Punto centro = (i % 2 == 0) ? Punto{-16.0, 0.0} : Punto{16.0, 0.0};
                domicilios[i] = punto_disco(rng_casa, centro, 2.5);
            }
            else if (s.geography == "inverted")
            {
                const double angulo = uniforme(rng_casa, 0.0, kDosPi);
                const double radio = uniforme(rng_casa, 22.0, 35.0);
                domicilios[i] = {radio * std::cos(angulo), radio * std::sin(angulo)};
            }
            else if (s.geography == "corridor")
            {
                const double x = (i % 2 == 0) ? uniforme(rng_casa, 0.0, 3.0)
                                              : uniforme(rng_casa, 47.0, 50.0);
                domicilios[i] = {x, uniforme(rng_casa, -2.0, 2.0)};
            }
            else if (s.geography == "gradient")
            {
                if (i < s.far_count)
                {
                    g.es_lejano[i] = 1;
                    const double angulo = uniforme(rng_casa, 0.0, kDosPi);
                    const double radio = std::max(0.5, s.far_distance);
                    domicilios[i] = {radio * std::cos(angulo), radio * std::sin(angulo)};
                }
                else
                {
                    domicilios[i] = punto_disco(rng_casa, {0.0, 0.0}, radio_cerca);
                }
            }
        }

        // Centroide de las sedes de partido: eje de la distancia de control.
        Punto centroide{0.0, 21.0};
        centroide = {0.0, 0.0};
        for (const Punto &p : sedes_partido)
        {
            centroide.x += p.x;
            centroide.y += p.y;
        }
        centroide.x /= static_cast<double>(M);
        centroide.y /= static_cast<double>(M);

        // --- Equipos ---
        for (int i = 0; i < 2 * M; ++i)
        {
            dom::Equipo e;
            e.id = i + 1;
            e.nombre = "Equipo " + std::to_string(e.id);
            inst.equipos.push_back(e);
        }

        // --- Sedes de partido y domicilios ---
        for (int i = 0; i < M; ++i)
        {
            dom::Sede sede;
            sede.id = i + 1;
            sede.nombre = "Sede partido " + std::to_string(i + 1);
            sede.latitud = latitud_de(sedes_partido[i].y);
            sede.longitud = longitud_de(sedes_partido[i].x);
            inst.sedes.push_back(sede);
        }
        for (int i = 0; i < R; ++i)
        {
            dom::Sede casa;
            casa.id = 1000 + i;
            casa.nombre = "Domicilio " + std::to_string(i + 1);
            casa.latitud = latitud_de(domicilios[i].y);
            casa.longitud = longitud_de(domicilios[i].x);
            inst.sedes.push_back(casa);

            const double dx = domicilios[i].x - centroide.x;
            const double dy = domicilios[i].y - centroide.y;
            const double d = std::hypot(dx, dy);
            g.distancia_control_exacta.push_back(d);
            g.distancia_control_redondeada.push_back(
                static_cast<int>(std::llround(d)));
        }

        // --- Calendario por rondas ---
        const int rounds = (M + wave - 1) / wave;
        int step = 190;
        if (s.temporal == "short")
            step = 160;
        else if (s.temporal == "long")
            step = 260;
        else if (s.temporal == "overnight")
            step = 190;

        // Si hay muchas rondas se comprime el paso para que la última empiece
        // antes de las 23:00; el diseño evita combinaciones que rompan el hueco
        // mínimo entre rondas (62 min, suficiente para la geografía más ancha).
        if (rounds > 1 && step * (rounds - 1) > (1380 - 540))
        {
            step = std::max(150, (1380 - 540) / (rounds - 1));
        }
        int base = 540;
        const int ultimo_inicio_previsto = base + (rounds - 1) * step + 8;
        if (s.temporal == "overnight")
        {
            base += 1410 - ultimo_inicio_previsto;
        }
        else if (ultimo_inicio_previsto > 1380)
        {
            base -= ultimo_inicio_previsto - 1380;
        }
        if (base < 0)
        {
            base = 0;
        }

        // --- Partidos y plazas ---
        std::mt19937_64 rng_horario(semilla_stream(s.seed, 3));
        std::mt19937_64 rng_pago(semilla_stream(s.seed, 4));
        for (int i = 0; i < M; ++i)
        {
            const int ronda = i / wave;
            const int inicio = base + ronda * step + uniforme_entero(rng_horario, 0, 8);
            const int fin = inicio + 90;

            dom::Partido p;
            p.id = i + 1;
            p.sede_id = i + 1;
            p.inicio = minuto_a_epoch(t0, inicio);
            p.final = minuto_a_epoch(t0, fin);
            p.equipo_local_id = 2 * i + 1;
            p.equipo_visitante_id = 2 * i + 2;
            inst.partidos.push_back(p);

            double factor = 1.0;
            if (s.pay == "heterogeneous")
            {
                static constexpr double kFactores[] = {0.55, 0.75, 0.95, 1.0,
                                                        1.15, 1.4, 1.75, 2.1};
                const int idx = uniforme_entero(rng_pago, 0,
                                                static_cast<int>(std::size(kFactores)) - 1);
                factor = kFactores[idx];
            }
            else if (s.pay != "homogeneous")
            {
                throw std::runtime_error("estructura de pago desconocida: " + s.pay);
            }

            constexpr double kBasePrincipal = 45.0;
            constexpr double kBaseAsistente = 25.0;
            constexpr double kBaseAnotador = 22.0;
            const std::array<std::pair<dom::Rol, double>, 3> roles{{
                {dom::Rol::Principal, kBasePrincipal},
                {dom::Rol::Asistente, kBaseAsistente},
                {dom::Rol::Anotador, kBaseAnotador},
            }};
            for (int k = 0; k < 3; ++k)
            {
                dom::Plaza plaza;
                plaza.id = 3 * i + k + 1;
                plaza.partido_id = p.id;
                plaza.rol = roles[k].first;
                // Las principales exigen 2 en el caso restringido; las anclas
                // tienen nivel 3. En el resto todo exige 1 (todos son nivel 3).
                plaza.nivel_requerido =
                    (s.constraints == "tight" && k == 0) ? 2 : 1;
                plaza.retribucion = std::round(roles[k].second * factor * 100.0) / 100.0;
                inst.plazas.push_back(plaza);
            }
        }

        // --- Árbitros ---
        for (int i = 0; i < R; ++i)
        {
            std::mt19937_64 rng_ref(
                semilla_stream(s.seed, 5, static_cast<std::uint64_t>(i)));
            std::mt19937_64 rng_vetos(
                semilla_stream(s.seed, 6, static_cast<std::uint64_t>(i)));
            dom::Arbitro a;
            a.id = i + 1;
            a.domicilio_id = 1000 + i;
            const bool ancla = (i < wave);

            if (s.constraints == "tight")
            {
                a.nivel = ancla ? 3 : uniforme_entero(rng_ref, 1, 3);
            }
            else
            {
                a.nivel = 3;
            }

            if (s.constraints == "tight" && !ancla)
            {
                // Vetos sobre equipos que juegan ese día (los ids de equipo son
                // 1..2M). Un ancla nunca tiene vetos.
                const int n_vetos = uniforme_entero(rng_vetos, 0, std::min(2, 2 * M));
                std::vector<int> equipos;
                for (int t = 0; t < 2 * M; ++t)
                    equipos.push_back(t + 1);
                std::shuffle(equipos.begin(), equipos.end(), rng_vetos);
                a.vetos.assign(equipos.begin(), equipos.begin() + n_vetos);
                std::sort(a.vetos.begin(), a.vetos.end());

                const int ventana_inicio = uniforme_entero(rng_ref, 480, 960);
                const int ventana_fin = uniforme_entero(
                    rng_ref, std::max(ventana_inicio + 120, 960), 1380);
                a.disponibilidad_inicio = minuto_a_epoch(t0, ventana_inicio);
                a.disponibilidad_fin = minuto_a_epoch(t0, ventana_fin);
            }
            else
            {
                // Disponibilidad de día completo, incluidas salidas antes de
                // medianoche y partidos que empiezan a las 23:30.
                a.disponibilidad_inicio = t0;
                a.disponibilidad_fin = minuto_a_epoch(t0, 1440);
            }
            inst.arbitros.push_back(a);
        }

        return g;
    }

    std::string escapar_csv(const std::string &s)
    {
        std::string out;
        out.reserve(s.size());
        for (const char c : s)
        {
            if (c == ',' || c == '\n' || c == '\r' || c == '"')
                out.push_back(' ');
            else
                out.push_back(c);
        }
        return out;
    }

    const char *kCabeceraResultado =
        "scenario_id,suite,variant,repeat,seed,estado,causa,hay_solucion,optima,"
        "n_refs,n_plazas,n_candidatos,n_candidatos_medio,n_candidatos_max,"
        "ms_generacion,ms_construccion,ms_busqueda,ms_total,rss_pico_kb,"
        "nodos_creados,nodos_expandidos,hijos_descartados,extracciones_obsoletas,"
        "estados_distintos,max_abierta,memoria_arena,memoria_abierta,memoria_tabla,"
        "memoria_total,coste_centimos,coste_objetivo_centimos,"
        "retribucion_cubierta_centimos,retribucion_perdida_centimos,"
        "penalizacion_equidad_centimos,coste_tiempo_centimos,plazas_cubiertas,"
        "principales_total,principales_cubiertas,minutos_viaje,minutos_espera,"
        "minutos_partido,minutos_totales,euros_por_hora,arbitros_usados,"
        "arbitros_disponibles,max_nodos_usado,mensaje\n";

    const char *kCabeceraArbitros =
        "scenario_id,variant,repeat,arbitro_id,es_lejano,distancia_control,"
        "trabaja,n_plazas,retribucion_centimos,euros_por_hora,minutos_viaje,"
        "minutos_espera,minutos_partido,minutos_totales,n_desplazamientos\n";

    std::string causa_texto(alg::CausaParada c)
    {
        switch (c)
        {
        case alg::CausaParada::Optima:
            return "optima";
        case alg::CausaParada::SinSolucion:
            return "sin_solucion";
        case alg::CausaParada::PresupuestoAgotado:
            return "presupuesto_agotado";
        }
        return "desconocida";
    }

    std::size_t rss_pico_kb()
    {
        rusage uso{};
        if (getrusage(RUSAGE_SELF, &uso) == 0 && uso.ru_maxrss > 0)
        {
            return static_cast<std::size_t>(uso.ru_maxrss);
        }
        return 0;
    }

    /// Resultado completo de un trabajo antes de serializarlo a CSV.
    struct Salida
    {
        std::string estado = "error";
        std::string causa;
        bool hay_solucion = false;
        bool optima = false;
        int n_refs = 0;
        int n_plazas = 0;
        std::size_t n_candidatos = 0;
        double n_candidatos_medio = 0.0;
        std::size_t n_candidatos_max = 0;
        double ms_generacion = 0.0;
        double ms_construccion = 0.0;
        double ms_busqueda = 0.0;
        double ms_total = 0.0;
        std::size_t rss_pico_kb = 0;
        std::size_t nodos_creados = 0;
        std::size_t nodos_expandidos = 0;
        std::size_t hijos_descartados = 0;
        std::size_t extracciones_obsoletas = 0;
        std::size_t estados_distintos = 0;
        std::size_t max_abierta = 0;
        std::size_t memoria_arena = 0;
        std::size_t memoria_abierta = 0;
        std::size_t memoria_tabla = 0;
        std::size_t memoria_total = 0;
        long long coste_centimos = 0;
        long long coste_objetivo_centimos = 0;
        long long retribucion_cubierta_centimos = 0;
        long long retribucion_perdida_centimos = 0;
        long long penalizacion_equidad_centimos = 0;
        long long coste_tiempo_centimos = 0;
        std::size_t plazas_cubiertas = 0;
        std::size_t principales_total = 0;
        std::size_t principales_cubiertas = 0;
        int minutos_viaje = 0;
        int minutos_espera = 0;
        int minutos_partido = 0;
        int minutos_totales = 0;
        double euros_por_hora = 0.0;
        std::size_t arbitros_usados = 0;
        std::size_t arbitros_disponibles = 0;
        std::size_t max_nodos_usado = 0;
        std::string mensaje;
        std::vector<std::string> lineas_arbitros;
    };

    std::string linea_resultado(const Spec &s, const Salida &o)
    {
        std::ostringstream os;
        os << std::setprecision(12);
        os << escapar_csv(s.scenario_id) << ','
           << escapar_csv(s.suite) << ','
           << escapar_csv(s.variant) << ','
           << s.repeat << ','
           << s.seed << ','
           << o.estado << ','
           << o.causa << ','
           << (o.hay_solucion ? 1 : 0) << ','
           << (o.optima ? 1 : 0) << ','
           << o.n_refs << ','
           << o.n_plazas << ','
           << o.n_candidatos << ','
           << o.n_candidatos_medio << ','
           << o.n_candidatos_max << ','
           << o.ms_generacion << ','
           << o.ms_construccion << ','
           << o.ms_busqueda << ','
           << o.ms_total << ','
           << o.rss_pico_kb << ','
           << o.nodos_creados << ','
           << o.nodos_expandidos << ','
           << o.hijos_descartados << ','
           << o.extracciones_obsoletas << ','
           << o.estados_distintos << ','
           << o.max_abierta << ','
           << o.memoria_arena << ','
           << o.memoria_abierta << ','
           << o.memoria_tabla << ','
           << o.memoria_total << ','
           << o.coste_centimos << ','
           << o.coste_objetivo_centimos << ','
           << o.retribucion_cubierta_centimos << ','
           << o.retribucion_perdida_centimos << ','
           << o.penalizacion_equidad_centimos << ','
           << o.coste_tiempo_centimos << ','
           << o.plazas_cubiertas << ','
           << o.principales_total << ','
           << o.principales_cubiertas << ','
           << o.minutos_viaje << ','
           << o.minutos_espera << ','
           << o.minutos_partido << ','
           << o.minutos_totales << ','
           << o.euros_por_hora << ','
           << o.arbitros_usados << ','
           << o.arbitros_disponibles << ','
           << o.max_nodos_usado << ','
           << escapar_csv(o.mensaje) << '\n';
        return os.str();
    }

    /// Ejecuta el trabajo descrito por `s` y rellena `o`, incluidas las líneas
    /// por árbitro. Las excepciones se capturan en `main`, que aún escribe la
    /// fila de error para que el supervisor no pierda el trabajo.
    void procesar(const Spec &s, Salida &o)
    {
        const auto ahora = [] { return std::chrono::steady_clock::now(); };
        const auto ms_desde = [](std::chrono::steady_clock::time_point inicio) {
            return std::chrono::duration<double, std::milli>(
                       std::chrono::steady_clock::now() - inicio)
                .count();
        };

        const auto variante = alg::variante_desde_texto(s.variant);
        if (!variante || !alg::variante_disponible(*variante))
        {
            throw std::runtime_error("variante no disponible: " + s.variant);
        }
        alg::ParametrosObjetivo parametros;
        parametros.variante = *variante;

        // 1. Generación sintética de la instancia (fuera del tiempo de
        //    construcción estática, que se mide por separado).
        const auto t_generacion = ahora();
        InstanciaGenerada generada = generar_instancia(s);
        o.ms_generacion = ms_desde(t_generacion);

        // 2. Fases 1-5 reales, exactamente las que usa el programa principal.
        const auto t_construccion = ahora();
        const std::vector<alg::GrupoDia> grupos =
            alg::agrupar_por_dia(generada.instancia);
        if (grupos.size() != 1)
        {
            throw std::runtime_error("la instancia sintetica debe tener una sola jornada");
        }
        ProveedorSintetico proveedor;
        const alg::InstanciaDia dia = alg::construir_instancia_dia(
            generada.instancia, grupos.front(), proveedor);
        o.ms_construccion = ms_desde(t_construccion);

        o.n_refs = static_cast<int>(dia.n_arbitros());
        o.n_plazas = static_cast<int>(dia.n_plazas());
        o.arbitros_disponibles = dia.arbitros.size();
        o.n_candidatos = dia.candidatos.size();
        std::size_t suma_candidatos = 0;
        std::size_t max_candidatos = 0;
        for (std::size_t p = 0; p < dia.n_plazas(); ++p)
        {
            const std::size_t n = dia.n_candidatos(p);
            suma_candidatos += n;
            max_candidatos = std::max(max_candidatos, n);
            if (dia.plazas[p].es_principal())
                ++o.principales_total;
        }
        o.n_candidatos_max = max_candidatos;
        o.n_candidatos_medio =
            dia.n_plazas() == 0
                ? 0.0
                : static_cast<double>(suma_candidatos) /
                      static_cast<double>(dia.n_plazas());

        if (dia.n_arbitros() == 0 || dia.n_plazas() == 0)
        {
            throw std::runtime_error("el escenario sintetico no tiene arbitros o plazas");
        }

        // 3. Búsqueda real con el presupuesto de nodos indicado.
        alg::Arena arena(dia.n_arbitros());
        alg::OpcionesBusqueda opciones_busqueda;
        opciones_busqueda.max_nodos = s.max_nodes;
        const auto t_busqueda = ahora();
        const alg::ResultadoBusqueda resultado =
            alg::buscar_dijkstra(arena, dia, parametros, opciones_busqueda);
        o.ms_busqueda = ms_desde(t_busqueda);

        o.causa = causa_texto(resultado.causa);
        o.hay_solucion = resultado.hay_solucion;
        o.optima = (resultado.causa == alg::CausaParada::Optima &&
                    resultado.hay_solucion);
        if (resultado.causa == alg::CausaParada::Optima)
            o.estado = "optima";
        else if (resultado.causa == alg::CausaParada::SinSolucion)
            o.estado = "sin_solucion";
        else
            o.estado = "presupuesto_agotado";

        o.nodos_creados = resultado.nodos_creados;
        o.nodos_expandidos = resultado.nodos_expandidos;
        o.hijos_descartados = resultado.hijos_descartados;
        o.extracciones_obsoletas = resultado.extracciones_obsoletas;
        o.estados_distintos = resultado.estados_distintos;
        o.max_abierta = resultado.max_abierta;
        o.memoria_arena = resultado.memoria_arena;
        o.memoria_abierta = resultado.memoria_abierta;
        o.memoria_tabla = resultado.memoria_tabla;
        o.memoria_total =
            resultado.memoria_arena + resultado.memoria_abierta +
            resultado.memoria_tabla;

        o.coste_centimos = static_cast<long long>(resultado.coste);
        o.coste_objetivo_centimos =
            static_cast<long long>(resultado.coste_objetivo_centimos);

        // 4. Métricas reconstruidas de la solución (también si es la mejor
        //    encontrada antes de agotar presupuesto, aunque el análisis de
        //    calidad solo usará las óptimas).
        alg::MetricasJornada metricas;
        bool hay_metricas = false;
        if (resultado.hay_solucion && resultado.solucion.has_value())
        {
            metricas = alg::calcular_metricas(dia, *resultado.solucion, *variante);
            hay_metricas = true;

            for (std::size_t nivel = 0; nivel < dia.n_plazas(); ++nivel)
            {
                const int arbitro = resultado.solucion->decisiones[nivel].arbitro_global;
                if (arbitro >= 0)
                {
                    ++o.plazas_cubiertas;
                    if (dia.plazas[nivel].es_principal())
                        ++o.principales_cubiertas;
                }
            }

            o.coste_tiempo_centimos =
                static_cast<long long>(metricas.coste_tiempo_centimos);
            o.retribucion_cubierta_centimos =
                static_cast<long long>(metricas.retribucion_cubierta_centimos);
            o.retribucion_perdida_centimos =
                static_cast<long long>(metricas.retribucion_perdida_centimos);
            o.penalizacion_equidad_centimos =
                static_cast<long long>(metricas.penalizacion_equidad_centimos);
            o.minutos_viaje = metricas.minutos_viaje;
            o.minutos_espera = metricas.minutos_espera;
            o.minutos_partido = metricas.minutos_partido;
            o.minutos_totales = metricas.minutos_totales;
            o.euros_por_hora = metricas.euros_por_hora;
            o.arbitros_usados = metricas.arbitros.size();
        }

        // 5. Una fila por árbitro disponible, trabaje o no. Las métricas
        //    individuales existen solo para los que tienen alguna plaza.
        std::unordered_map<int, const alg::MetricasArbitro *> por_id;
        if (hay_metricas)
        {
            por_id.reserve(metricas.arbitros.size() * 2 + 1);
            for (const alg::MetricasArbitro &ma : metricas.arbitros)
                por_id.emplace(ma.arbitro_global, &ma);
        }

        o.lineas_arbitros.reserve(dia.arbitros.size());
        for (std::size_t i = 0; i < dia.arbitros.size(); ++i)
        {
            const int gid = dia.arbitros[i].id_global;
            // Los ids globales del generador son 1..R en el mismo orden en que
            // se crearon los domicilios; la compactación conserva ese orden.
            const int idx = gid - 1;
            if (idx < 0 || idx >= static_cast<int>(generada.es_lejano.size()))
            {
                throw std::runtime_error("id de arbitro sintetico inesperado");
            }
            const auto it = por_id.find(gid);
            std::ostringstream os;
            os << std::setprecision(12);
            os << escapar_csv(s.scenario_id) << ','
               << escapar_csv(s.variant) << ','
               << s.repeat << ','
               << gid << ','
               << static_cast<int>(generada.es_lejano[idx]) << ','
               << generada.distancia_control_exacta[idx] << ',';
            if (it != por_id.end())
            {
                const alg::MetricasArbitro &ma = *it->second;
                os << 1 << ','
                   << ma.n_plazas << ','
                   << ma.retribucion_centimos << ','
                   << ma.euros_por_hora << ','
                   << ma.minutos_viaje << ','
                   << ma.minutos_espera << ','
                   << ma.minutos_partido << ','
                   << ma.minutos_totales << ','
                   << ma.n_desplazamientos << '\n';
            }
            else
            {
                os << 0 << ",0,0,,0,0,0,0,0\n";
            }
            o.lineas_arbitros.push_back(os.str());
        }
    }

} // namespace

int main(int argc, char **argv)
{
    std::string ruta_spec;
    std::string ruta_resultado;
    std::string ruta_arbitros;
    for (int i = 1; i < argc; ++i)
    {
        const std::string arg = argv[i];
        if (arg == "--spec" && i + 1 < argc)
            ruta_spec = argv[++i];
        else if (arg == "--resultado" && i + 1 < argc)
            ruta_resultado = argv[++i];
        else if (arg == "--arbitros" && i + 1 < argc)
            ruta_arbitros = argv[++i];
        else
        {
            std::cerr << "argumento desconocido o incompleto: " << arg << '\n';
            return 2;
        }
    }
    if (ruta_spec.empty() || ruta_resultado.empty() || ruta_arbitros.empty())
    {
        std::cerr << "uso: ejecutor --spec F --resultado F --arbitros F\n";
        return 2;
    }

    Spec spec;
    try
    {
        spec = leer_spec(ruta_spec);
    }
    catch (const std::exception &e)
    {
        std::cerr << "error leyendo especificacion: " << e.what() << '\n';
        return 2;
    }

    const auto t_proceso = std::chrono::steady_clock::now();
    Salida salida;
    salida.max_nodos_usado = spec.max_nodes;
    try
    {
        procesar(spec, salida);
    }
    catch (const std::bad_alloc &)
    {
        salida.estado = "memoria_agotada";
        salida.mensaje = "std::bad_alloc durante la ejecucion";
    }
    catch (const std::exception &e)
    {
        salida.estado = "error";
        salida.mensaje = e.what();
    }

    salida.ms_total = std::chrono::duration<double, std::milli>(
                          std::chrono::steady_clock::now() - t_proceso)
                          .count();
    salida.rss_pico_kb = rss_pico_kb();
    if (salida.n_refs == 0)
        salida.n_refs = spec.n_refs;
    if (salida.n_plazas == 0)
        salida.n_plazas = spec.n_matches * 3;

    {
        std::ofstream out(ruta_resultado);
        if (!out)
        {
            std::cerr << "no se puede escribir " << ruta_resultado << '\n';
            return 3;
        }
        out << kCabeceraResultado << linea_resultado(spec, salida);
    }
    {
        std::ofstream out(ruta_arbitros);
        if (!out)
        {
            std::cerr << "no se puede escribir " << ruta_arbitros << '\n';
            return 3;
        }
        out << kCabeceraArbitros;
        for (const std::string &linea : salida.lineas_arbitros)
            out << linea;
    }
    return salida.estado == "error" || salida.estado == "memoria_agotada" ? 4 : 0;
}
