"""
Paso 2 de correccion.md — backfill del rango afectado por la hora_llegada mala.

Re-corre el flujo del Bot 001 (descarga + UPSERT) por trozos de 15 días de
FECHA DE EMISIÓN (el reporte filtra por emisión), usando una carpeta de
descarga DEDICADA y limpia — evita el bug del CSV viejo bloqueado en Downloads
que hace que esperar_descarga matchee al instante y no baje nada.

Antes de subir cada trozo cuenta cuántas horas CAMBIARON (contra la DB) para
el reporte final. No toca config_tms.json.

Uso: python backfill_hora_llegada.py
"""
import sys
import time
from datetime import date, timedelta
from pathlib import Path

import psycopg2

import descargar_reporte_tms as bot

SCRIPT_DIR = Path(__file__).parent
CARPETA = SCRIPT_DIR / "descargas_backfill"

# Rango por FECHA DE EMISIÓN: las entregas con hora empiezan 2026-04-01 (se
# cubre desde una semana antes por guías emitidas a fin de marzo) hasta hoy.
# Se puede pasar el inicio como argumento para REANUDAR: python backfill_hora_llegada.py 2026-10-06
INICIO = date.fromisoformat(sys.argv[1]) if len(sys.argv) > 1 else date(2026, 3, 25)
FIN = date.fromisoformat(sys.argv[2]) if len(sys.argv) > 2 else date(2026, 12, 22)
TROZO = 15

bot.log.info(f"BACKFILL hora_llegada {INICIO} -> {FIN} en trozos de {TROZO} dias (emision)")

CARPETA.mkdir(parents=True, exist_ok=True)
config = bot.cargar_config()
excluir_servicios = config.get("excluir_servicios", [])
excluir_clientes = config.get("excluir_clientes", [])
cfg_db = config["postgresql"]

trozos = []
cursor = INICIO
while cursor <= FIN:
    fin_trozo = min(cursor + timedelta(days=TROZO - 1), FIN)
    trozos.append((cursor.strftime("%Y-%m-%d"), fin_trozo.strftime("%Y-%m-%d")))
    cursor = fin_trozo + timedelta(days=1)

total_cambiadas = 0
trozos_fallidos = []

for n, (t_ini, t_fin) in enumerate(trozos, 1):
    bot.log.info(f"== Trozo {n}/{len(trozos)}: {t_ini} a {t_fin} " + "=" * 30)
    archivo = None
    for intento in (1, 2):
        try:
            bot.limpiar_previos(CARPETA)
            momento_inicio = time.time()
            driver = bot.crear_navegador(CARPETA)
            try:
                bot.hacer_login(driver, config["tms"]["url"], config["tms"]["usuario"], config["tms"]["clave"])
                bot.navegar_a_informe(driver)
                bot.setear_fechas_y_buscar(driver, t_ini, t_fin)
                bot.descargar_csv(driver)
                archivo = bot.esperar_descarga(CARPETA, timeout=300)
            finally:
                time.sleep(3)
                driver.quit()
            # Guarda: el CSV debe ser NUEVO (creado tras iniciar el trozo)
            if archivo.stat().st_mtime < momento_inicio:
                raise Exception(f"CSV no es nuevo (mtime {archivo.stat().st_mtime}): la descarga no bajo")
            break
        except Exception as e:
            archivo = None
            bot.log.warning(f"Trozo {n} intento {intento} fallo: {type(e).__name__}: {e}")
            if intento == 2:
                trozos_fallidos.append((t_ini, t_fin))

    if not archivo:
        continue

    # ¿Cuántas horas cambian con este CSV? (antes de pisarlas)
    df = bot.leer_csv(archivo, excluir_servicios=excluir_servicios, excluir_clientes=excluir_clientes)
    df = df[df["hora_llegada"].notna() & (df["hora_llegada"] != "")]
    cambiadas = 0
    if len(df):
        conn = bot.conectar_db(cfg_db)
        cur = conn.cursor()
        cur.execute(
            "SELECT guia, hora_llegada FROM informe_guias_tms WHERE guia IN %s",
            (tuple(df["guia"]),),
        )
        db_horas = {g: (h or "").strip() for g, h in cur.fetchall()}
        conn.close()
        cambiadas = sum(
            1 for g, h in zip(df["guia"], df["hora_llegada"])
            if g in db_horas and db_horas[g] != h.strip()
        )

    bot.upsert_csv(archivo, cfg_db, excluir_servicios=excluir_servicios, excluir_clientes=excluir_clientes)
    total_cambiadas += cambiadas
    bot.log.info(f"Trozo {n} OK: {len(df)} guias con hora, {cambiadas} horas corregidas (acumulado: {total_cambiadas})")

bot.log.info("=" * 50)
bot.log.info(f"BACKFILL TERMINADO: {len(trozos) - len(trozos_fallidos)}/{len(trozos)} trozos OK")
bot.log.info(f"Horas corregidas en total: {total_cambiadas}")
if trozos_fallidos:
    bot.log.info(f"TROZOS FALLIDOS: {', '.join(f'{a} a {b}' for a, b in trozos_fallidos)}")
bot.log.info("=" * 50)
