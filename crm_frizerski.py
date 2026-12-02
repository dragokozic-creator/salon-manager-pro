import os
import sys
import sqlite3
from datetime import datetime, timedelta
import pandas as pd
import streamlit as st


def get_app_dir():
    """Vraća mapu u kojoj se nalazi .exe ili glavna skripta."""
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))


DB_PATH = os.path.join(get_app_dir(), "frizerski_crm.db")


def get_conn():
    return sqlite3.connect(DB_PATH)


# --- LOGIKA BAZE PODATAKA ---
def init_db():
    conn = get_conn()
    c = conn.cursor()
    c.execute(
        """CREATE TABLE IF NOT EXISTS klijenti 
                 (id INTEGER PRIMARY KEY AUTOINCREMENT, ime TEXT, telefon TEXT, 
                  usluga TEXT, datum TEXT, kraj_termina TEXT, status INTEGER DEFAULT 0)"""
    )
    try:
        c.execute("ALTER TABLE klijenti ADD COLUMN kraj_termina TEXT")
    except sqlite3.OperationalError:
        pass
    try:
        c.execute("ALTER TABLE klijenti ADD COLUMN status INTEGER DEFAULT 0")
    except sqlite3.OperationalError:
        pass

    c.execute(
        """CREATE TABLE IF NOT EXISTS cjenik (usluga TEXT PRIMARY KEY, cijena REAL)"""
    )
    c.execute("SELECT COUNT(*) FROM cjenik")
    if c.fetchone()[0] == 0:
        usluge = [
            ("Šišanje", 15.0),
            ("Bojanje", 40.0),
            ("Feniranje", 10.0),
            ("Svečana frizura", 50.0),
        ]
        c.executemany("INSERT INTO cjenik VALUES (?,?)", usluge)

    conn.commit()
    conn.close()


def dohvati_podatke():
    conn = get_conn()
    df = pd.read_sql_query(
        "SELECT k.*, c.cijena FROM klijenti k LEFT JOIN cjenik c ON k.usluga = c.usluga",
        conn,
    )
    conn.close()
    return df


def generiraj_sve_slotove(datum_obj):
    slotovi = []
    vrijeme = datetime.combine(datum_obj, datetime.strptime("08:00", "%H:%M").time())
    kraj_rada = datetime.combine(datum_obj, datetime.strptime("16:00", "%H:%M").time())
    while vrijeme < kraj_rada:
        slotovi.append(vrijeme)
        vrijeme += timedelta(minutes=30)
    return slotovi


def siguran_split(tekst, index):
    if isinstance(tekst, str) and " " in tekst:
        dijelovi = tekst.split()
        return dijelovi[index] if len(dijelovi) > index else "?"
    return "?"


# --- UI POSTAVKE ---
st.set_page_config(page_title="Salon Manager Pro", layout="wide")
init_db()

if "edit_id" not in st.session_state:
    st.session_state.edit_id = None

tab1, tab2, tab3 = st.tabs(["📅 Aktivni Termini", "✅ Obavljeni Termini", "💰 Cjenik"])

svi_podaci = dohvati_podatke()
aktivni = svi_podaci[svi_podaci["status"] == 0]

# --- SIDEBAR: PAMETNI UPIS ---
st.sidebar.header("Uredi / Novi Termin")
with get_conn() as conn:
    popis_usluga = pd.read_sql_query("SELECT usluga FROM cjenik", conn)[
        "usluga"
    ].tolist()

ime_def, tel_def, usl_def = "", "", popis_usluga[0] if popis_usluga else ""
datum_def = datetime.now()
trajanje_def = 30

if st.session_state.edit_id:
    redovi_edit = svi_podaci[svi_podaci["id"] == st.session_state.edit_id]
    if not redovi_edit.empty:
        r_edit = redovi_edit.iloc[0]
        ime_def, tel_def, usl_def = r_edit["ime"], r_edit["telefon"], r_edit["usluga"]
        try:
            datum_pocetak = datetime.strptime(r_edit["datum"], "%Y-%m-%d %H:%M")
            datum_kraj = datetime.strptime(r_edit["kraj_termina"], "%Y-%m-%d %H:%M")
            datum_def = datum_pocetak
            trajanje_def = int((datum_kraj - datum_pocetak).total_seconds() / 60)
            if trajanje_def not in [30, 60, 90, 120, 180]:
                trajanje_def = 30
        except Exception:
            pass
        st.sidebar.warning(f"Uređujete klijenta ID: {st.session_state.edit_id}")

# --- FILTRIRANJE DOSTUPNIH VREMENA ZA ODABRANI DATUM ---
n_dat = st.sidebar.date_input("Datum", datum_def.date())
svi_slotovi_obj = generiraj_sve_slotove(n_dat)
zauzeti_za_dan = (
    aktivni[aktivni["datum"].astype(str).str.contains(str(n_dat), na=False)]
    if not aktivni.empty
    else pd.DataFrame()
)

dostupna_vremena = []
for slot in svi_slotovi_obj:
    je_zauzeto = False
    for _, r in zauzeti_za_dan.iterrows():
        try:
            if st.session_state.edit_id and r["id"] == st.session_state.edit_id:
                continue
            s = datetime.strptime(str(r["datum"]), "%Y-%m-%d %H:%M")
            e = datetime.strptime(str(r["kraj_termina"]), "%Y-%m-%d %H:%M")
            if s <= slot < e:
                je_zauzeto = True
                break
        except Exception:
            pass
    if not je_zauzeto:
        dostupna_vremena.append(slot.strftime("%H:%M"))

trenutno_vrijeme_tekst = datum_def.strftime("%H:%M")
if st.session_state.edit_id and trenutno_vrijeme_tekst not in dostupna_vremena:
    dostupna_vremena.append(trenutno_vrijeme_tekst)
    dostupna_vremena.sort()

with st.sidebar.form("forma_rezervacija"):
    n_ime = st.text_input("Ime i prezime", value=ime_def)
    n_tel = st.text_input("Telefon", value=tel_def)
    n_usl = st.selectbox(
        "Usluga",
        popis_usluga,
        index=popis_usluga.index(usl_def) if usl_def in popis_usluga else 0,
    )

    n_vri = st.selectbox(
        "Dostupno vrijeme (08-16h)",
        dostupna_vremena,
        index=(
            dostupna_vremena.index(trenutno_vrijeme_tekst)
            if trenutno_vrijeme_tekst in dostupna_vremena
            else 0
        ),
    )

    n_trajanje = st.select_slider(
        "Trajanje (min)", options=[30, 60, 90, 120, 180], value=trajanje_def
    )

    if st.form_submit_button("Spremi"):
        if n_ime and n_tel and n_vri:
            start_dt = datetime.combine(
                n_dat, datetime.strptime(n_vri, "%H:%M").time()
            )
            kraj_dt = start_dt + timedelta(minutes=n_trajanje)
            s_str, e_str = (
                start_dt.strftime("%Y-%m-%d %H:%M"),
                kraj_dt.strftime("%Y-%m-%d %H:%M"),
            )

            if kraj_dt.time() > datetime.strptime(
                "16:00", "%H:%M"
            ).time() and kraj_dt.time() != datetime.strptime("00:00", "%H:%M").time():
                st.error("❌ Termin izlazi iz radnog vremena!")
            else:
                with get_conn() as conn:
                    c = conn.cursor()
                    if st.session_state.edit_id:
                        c.execute(
                            "UPDATE klijenti SET ime=?, telefon=?, usluga=?, datum=?, kraj_termina=? WHERE id=?",
                            (n_ime, n_tel, n_usl, s_str, e_str, st.session_state.edit_id),
                        )
                    else:
                        c.execute(
                            "INSERT INTO klijenti (ime, telefon, usluga, datum, kraj_termina, status) VALUES (?,?,?,?,?,0)",
                            (n_ime, n_tel, n_usl, s_str, e_str),
                        )
                    conn.commit()
                st.session_state.edit_id = None
                st.rerun()

if st.sidebar.button("Odustani / Novi"):
    st.session_state.edit_id = None
    st.rerun()

# --- GLAVNI PRIKAZ ---
with tab1:
    col_lista, col_razmak, col_slobodno = st.columns([3, 0.1, 0.8])
    with col_lista:
        st.subheader("📅 Aktivni termini")
        if not aktivni.empty:
            for _, red in aktivni.iterrows():
                with st.container(border=True):
                    c1, c2, c3 = st.columns([3, 2, 1.2])
                    vri = f"{siguran_split(red['datum'], 1)} - {siguran_split(red['kraj_termina'], 1)}"
                    c1.write(
                        f"**{red['ime']}** \n{red['usluga']} | {siguran_split(red['datum'], 0)}"
                    )
                    c2.write(f"⏰ {vri}  \n💰 {red['cijena']} €")
                    bc1, bc2, bc3 = c3.columns(3)
                    if bc1.button("✔️", key=f"ok_{red['id']}"):
                        with get_conn() as conn:
                            conn.cursor().execute(
                                "UPDATE klijenti SET status=1 WHERE id=?",
                                (red["id"],),
                            )
                        st.rerun()
                    if bc2.button("📝", key=f"ed_{red['id']}"):
                        st.session_state.edit_id = red["id"]
                        st.rerun()
                    if bc3.button("🗑️", key=f"dl_{red['id']}"):
                        with get_conn() as conn:
                            conn.cursor().execute(
                                "DELETE FROM klijenti WHERE id=?", (red["id"],)
                            )
                        st.rerun()
        else:
            st.info("Nema aktivnih termina.")

    with col_slobodno:
        st.subheader("🔍 Slobodno")
        if dostupna_vremena:
            grid_cols = st.columns(2)
            for idx, s in enumerate(dostupna_vremena):
                grid_cols[idx % 2].write(f" `{s}`")
        else:
            st.error("Nema slobodno.")

# --- ARHIVA I CJENIK ---
with tab2:
    st.subheader("📂 Obavljeni termini")
    prosli = svi_podaci[svi_podaci["status"] == 1]
    if not prosli.empty:
        st.metric("Ukupno zarađeno", f"{prosli['cijena'].sum():.2f} €")
        st.dataframe(
            prosli[["ime", "usluga", "datum", "cijena"]],
            use_container_width=True,
            hide_index=True,
        )
    else:
        st.info("Arhiva je prazna.")

with tab3:
    st.subheader("💰 Cjenik")
    c_l, c_d = st.columns(2)
    with get_conn() as conn:
        df_c = pd.read_sql_query("SELECT * FROM cjenik", conn)
    with c_l:
        st.dataframe(df_c, use_container_width=True, hide_index=True)
    with c_d:
        n_u = st.text_input("Naziv usluge")
        n_c = st.number_input("Cijena (€)", min_value=0.0, step=0.5)
        if st.button("Spremi uslugu"):
            if n_u:
                with get_conn() as conn:
                    conn.cursor().execute(
                        "INSERT OR REPLACE INTO cjenik VALUES (?,?)", (n_u, n_c)
                    )
                    conn.commit()
                st.rerun()