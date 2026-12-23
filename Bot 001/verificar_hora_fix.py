"""
Paso 1 de correccion.md — verificación SIN escribir:
descarga el CSV del rango indicado y compara la hora_llegada fresca del TMS
contra la almacenada en informe_guias_tms. NO hace UPSERT.

Uso: python verificar_hora_fix.py 2026-12-08 2026-12-21
"""
import sys
import json
from pathlib import Path

import descargar_reporte_tms as bot

SCRIPT_DIR = Path(__file__).parent

FECHA_INI = sys.argv[1] if len(sys.argv) > 1 else "2026-12-15"
FECHA_FIN = sys.argv[2] if len(sys.argv) > 2 else "2026-12-21"

config = bot.cargar_config()
carpeta = Path(config["descarga"]["carpeta_destino"])
excluir_servicios = config.get("excluir_servicios", [])
excluir_clientes = config.get("excluir_clientes", [])

# ── Descarga (mismo flujo del bot, sin tocar la DB) ──────────────────────────
driver = bot.crear_navegador(carpeta)
try:
    bot.hacer_login(driver, config["tms"]["url"], config["tms"]["usuario"], config["tms"]["clave"])
    bot.navegar_a_informe(driver)
    bot.limpiar_previos(carpeta)
    bot.setear_fechas_y_buscar(driver, FECHA_INI, FECHA_FIN)
    bot.descargar_csv(driver)
    archivo = bot.esperar_descarga(carpeta, timeout=300)
finally:
    import time
    time.sleep(3)
    driver.quit()
    bot.log.info("Navegador cerrado")

df = bot.leer_csv(archivo, excluir_servicios=excluir_servicios, excluir_clientes=excluir_clientes)
df = df[df["hora_llegada"].notna() & (df["hora_llegada"] != "")]
csv_horas = dict(zip(df["guia"], df["hora_llegada"]))
bot.log.info(f"CSV: {len(df)} guías con hora_llegada en {FECHA_INI}..{FECHA_FIN}")

# ── Comparación contra la DB ─────────────────────────────────────────────────
cfg_db = config["postgresql"]
conn = bot.conectar_db(cfg_db)
cur = conn.cursor()
guias = tuple(csv_horas.keys())
cur.execute(
    'SELECT guia, hora_llegada FROM informe_guias_tms WHERE guia IN %s', (guias,)
)
db_horas = dict(cur.fetchall())
conn.close()

cambiadas, iguales, nuevas, muestra = [], [], [], []
for g, h_nueva in csv_horas.items():
    if g not in db_horas:
        nuevas.append(g)
        continue
    h_vieja = db_horas[g]
    if h_vieja is None or h_vieja.strip() == "":
        nuevas.append(g)  # en DB no tenía hora
    elif h_vieja.strip() == h_nueva.strip():
        iguales.append(g)
    else:
        cambiadas.append(g)
        if len(muestra) < 10:
            muestra.append((g, h_vieja.strip(), h_nueva.strip()))

print("=" * 60)
print(f"Comparación hora_llegada TMS vs DB ({FECHA_INI}..{FECHA_FIN})")
print(f"  guías en CSV con hora : {len(csv_horas)}")
print(f"  CAMBIADAS (distinta)  : {len(cambiadas)}")
print(f"  iguales               : {len(iguales)}")
print(f"  nuevas/sin hora en DB : {len(nuevas)}")
print("Muestra (guia, DB vieja, TMS nueva):")
for g, v, n in muestra:
    print(f"  {g}: {v!r} -> {n!r}")
print("=" * 60)
print(f"ARCHIVO_CSV={archivo}")
