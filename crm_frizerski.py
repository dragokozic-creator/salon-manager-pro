from datetime import date, datetime, timedelta
import os
import sqlite3
import sys
import pandas as pd
import streamlit as st


def get_app_dir():
    """Vraća mapu u kojoj se nalazi .exe ili glavna skripta."""
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))


DB_PATH = os.path.join(get_app_dir(), "frizerski_crm.db")
REFERENTNI_DATUM_ZAKON = date(2026, 9, 10)


def get_conn():
    return sqlite3.connect(DB_PATH)


def format_datum_hr(datum_str):
    if not datum_str:
        return "10.09.2026."
    s = str(datum_str).strip()
    for fmt in ("%Y-%m-%d", "%d.%m.%Y", "%d.%m.%Y."):
        try:
            return datetime.strptime(s, fmt).strftime("%d.%m.%Y.")
        except ValueError:
            continue
    return s


def parse_datum_obj(datum_str):
    if not datum_str:
        return REFERENTNI_DATUM_ZAKON
    s = str(datum_str).strip()
    for fmt in ("%Y-%m-%d", "%d.%m.%Y", "%d.%m.%Y."):
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    return REFERENTNI_DATUM_ZAKON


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
        """CREATE TABLE IF NOT EXISTS cjenik 
                 (usluga TEXT PRIMARY KEY, cijena REAL, 
                  sidrena_cijena REAL, datum_sidra TEXT DEFAULT '2026-09-10')"""
    )
    try:
        c.execute("ALTER TABLE cjenik ADD COLUMN sidrena_cijena REAL")
    except sqlite3.OperationalError:
        pass
    try:
        c.execute(
            "ALTER TABLE cjenik ADD COLUMN datum_sidra TEXT DEFAULT '2026-09-10'"
        )
    except sqlite3.OperationalError:
        pass

    # Postojećim redovima u cjeniku popuni sidrenu cijenu i datum ako nedostaju
    c.execute(
        """UPDATE cjenik 
           SET sidrena_cijena = cijena 
           WHERE sidrena_cijena IS NULL"""
    )
    c.execute(
        """UPDATE cjenik 
           SET datum_sidra = '2026-09-10' 
           WHERE datum_sidra IS NULL OR TRIM(datum_sidra) = ''"""
    )

    c.execute("SELECT COUNT(*) FROM cjenik")
    if c.fetchone()[0] == 0:
        usluge = [
            ("Šišanje", 15.0, 15.0, "2026-09-10"),
            ("Bojanje", 40.0, 40.0, "2026-09-10"),
            ("Feniranje", 10.0, 10.0, "2026-09-10"),
            ("Svečana frizura", 50.0, 50.0, "2026-09-10"),
        ]
        c.executemany("INSERT INTO cjenik VALUES (?,?,?,?)", usluge)

    conn.commit()
    conn.close()


def format_eur(iznos):
    if iznos is None or pd.isna(iznos):
        return "—"
    return f"{float(iznos):.2f} €"


def format_sidrena_oznaka(sidrena_cijena, datum_sidra):
    oznaka_datuma = format_datum_hr(datum_sidra)
    if sidrena_cijena is None or pd.isna(sidrena_cijena):
        return f"Cijena na dan {oznaka_datuma}: nije unesena"
    return f"Cijena na dan {oznaka_datuma}: {float(sidrena_cijena):.2f} €"


def dohvati_podatke():
    conn = get_conn()
    df = pd.read_sql_query(
        """SELECT k.*, c.cijena, c.sidrena_cijena, c.datum_sidra
           FROM klijenti k 
           LEFT JOIN cjenik c ON k.usluga = c.usluga""",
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
    popis_usluga = pd.read_sql_query(
        "SELECT usluga FROM cjenik ORDER BY usluga", conn
    )["usluga"].tolist()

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
                    c1, c2, c3 = st.columns([3, 2.2, 1.2])
                    vri = f"{siguran_split(red['datum'], 1)} - {siguran_split(red['kraj_termina'], 1)}"
                    sidrena_txt = format_sidrena_oznaka(
                        red.get("sidrena_cijena"), red.get("datum_sidra")
                    )
                    c1.write(
                        f"**{red['ime']}** \n{red['usluga']} | {siguran_split(red['datum'], 0)}"
                    )
                    c2.write(
                        f"⏰ {vri}  \n💰 {format_eur(red['cijena'])}  \n_{sidrena_txt}_"
                    )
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
        st.metric(
            "Ukupno zarađeno (trenutna cijena)",
            f"{prosli['cijena'].fillna(0).sum():.2f} €",
        )
        prosli_prikaz = prosli.copy()
        prosli_prikaz["Trenutna cijena"] = prosli_prikaz["cijena"].apply(format_eur)
        prosli_prikaz["Sidrena cijena"] = prosli_prikaz.apply(
            lambda r: format_sidrena_oznaka(r.get("sidrena_cijena"), r.get("datum_sidra")),
            axis=1,
        )
        st.dataframe(
            prosli_prikaz[["ime", "usluga", "datum", "Trenutna cijena", "Sidrena cijena"]],
            use_container_width=True,
            hide_index=True,
        )
    else:
        st.info("Arhiva je prazna.")

with tab3:
    st.subheader("💰 Cjenik i sidrene cijene")
    st.caption(
        "Uz trenutnu cijenu prikazuje se i sidrena cijena na referentni dan (10.09.2026. za postojeće usluge, odnosno dan uvođenja usluge ako je uvedena nakon 10.09.2026.)."
    )
    c_l, c_d = st.columns([1.3, 1])

    with get_conn() as conn:
        df_c = pd.read_sql_query(
            """SELECT usluga, cijena, sidrena_cijena, COALESCE(datum_sidra, '2026-09-10') AS datum_sidra 
               FROM cjenik ORDER BY usluga""",
            conn,
        )

    with c_l:
        if not df_c.empty:
            df_c_prikaz = df_c.copy()
            df_c_prikaz["Trenutna cijena"] = df_c_prikaz["cijena"].apply(format_eur)
            df_c_prikaz["Sidrena cijena"] = df_c_prikaz.apply(
                lambda r: format_sidrena_oznaka(r["sidrena_cijena"], r["datum_sidra"]),
                axis=1,
            )
            st.dataframe(
                df_c_prikaz[["usluga", "Trenutna cijena", "Sidrena cijena"]],
                use_container_width=True,
                hide_index=True,
            )
        else:
            st.info("Cjenik je prazan.")

    with c_d:
        opcije_uredjivanja = ["➕ Nova usluga"] + df_c["usluga"].tolist()
        odabrano = st.selectbox(
            "Odaberi uslugu za uređivanje ili dodaj novu", opcije_uredjivanja
        )

        if odabrano == "➕ Nova usluga":
            naziv_def = ""
            cijena_def = 0.0
            sidrena_def = 0.0
            datum_sidra_def = REFERENTNI_DATUM_ZAKON
        else:
            red_c = df_c[df_c["usluga"] == odabrano].iloc[0]
            naziv_def = str(red_c["usluga"])
            cijena_def = float(red_c["cijena"] or 0.0)
            sidrena_def = float(
                red_c["sidrena_cijena"]
                if pd.notna(red_c["sidrena_cijena"])
                else cijena_def
            )
            datum_sidra_def = parse_datum_obj(red_c["datum_sidra"])

        with st.form("forma_cjenik"):
            n_u = st.text_input("Naziv usluge", value=naziv_def)
            n_c = st.number_input(
                "Trenutna cijena (€)", min_value=0.0, step=0.5, value=cijena_def
            )
            n_sidrena = st.number_input(
                "Sidrena cijena (€)",
                min_value=0.0,
                step=0.5,
                value=sidrena_def,
                help="Cijena koja je vrijedila na referentni dan (10.09.2026. ili dan uvođenja usluge).",
            )
            n_dat_sidra = st.date_input(
                "Datum sidrene cijene",
                value=datum_sidra_def,
                help="Zadano 10.09.2026.; za usluge nastale nakon tog datuma odaberi datum nastanka/ponude.",
            )

            col_spremi, col_obrisi = st.columns(2)
            spremi_klik = col_spremi.form_submit_button("Spremi cijenu")
            obrisi_klik = col_obrisi.form_submit_button(
                "Obriši uslugu", disabled=(odabrano == "➕ Nova usluga")
            )

            if spremi_klik:
                if n_u.strip():
                    sidrena_str = n_dat_sidra.strftime("%Y-%m-%d")
                    with get_conn() as conn:
                        c = conn.cursor()
                        if odabrano != "➕ Nova usluga" and odabrano != n_u.strip():
                            c.execute(
                                "DELETE FROM cjenik WHERE usluga=?", (odabrano,)
                            )
                        c.execute(
                            """INSERT INTO cjenik (usluga, cijena, sidrena_cijena, datum_sidra) 
                               VALUES (?, ?, ?, ?)
                               ON CONFLICT(usluga) DO UPDATE SET 
                                   cijena = excluded.cijena, 
                                   sidrena_cijena = excluded.sidrena_cijena,
                                   datum_sidra = excluded.datum_sidra""",
                            (
                                n_u.strip(),
                                float(n_c),
                                float(n_sidrena),
                                sidrena_str,
                            ),
                        )
                        conn.commit()
                    st.success("Cjenik i sidrena cijena su spremljeni.")
                    st.rerun()
                else:
                    st.error("Upiši naziv usluge.")

            if obrisi_klik and odabrano != "➕ Nova usluga":
                with get_conn() as conn:
                    conn.cursor().execute(
                        "DELETE FROM cjenik WHERE usluga=?", (odabrano,)
                    )
                    conn.commit()
                st.success(f"Usluga '{odabrano}' je obrisana.")
                st.rerun()