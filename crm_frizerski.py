from datetime import date, datetime, timedelta
import os
import sqlite3
import sys
import pandas as pd
import streamlit as st

try:
    import psycopg2
    from psycopg2.extras import RealDictCursor
except ImportError:
    psycopg2 = None


def get_app_dir():
    """Vraća mapu u kojoj se nalazi .exe ili glavna skripta."""
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))


DB_PATH = os.path.join(get_app_dir(), "frizerski_crm.db")
REFERENTNI_DATUM_ZAKON = date(2026, 9, 10)


def get_secret_value(key, default=None):
    try:
        if key in st.secrets:
            return st.secrets[key]
    except Exception:
        pass
    return os.environ.get(key, default)


def get_database_url():
    url = get_secret_value("DATABASE_URL")
    return str(url).strip() if url else ""


def is_postgres():
    return bool(get_database_url())


# --- KONEKCIJA I UPITI (POSTGRESQL / SUPABASE + SQLITE FALLBACK) ---
class DbCursorWrapper:
    def __init__(self, cursor, use_pg):
        self._cur = cursor
        self._use_pg = use_pg

    def _adapt_sql(self, sql):
        return sql.replace("?", "%s") if self._use_pg else sql

    def execute(self, sql, params=None):
        adapted = self._adapt_sql(sql)
        if params is None:
            self._cur.execute(adapted)
        else:
            self._cur.execute(adapted, params)
        return self

    def executemany(self, sql, seq_of_params):
        adapted = self._adapt_sql(sql)
        self._cur.executemany(adapted, seq_of_params)
        return self

    def fetchone(self):
        return self._cur.fetchone()

    def fetchall(self):
        return self._cur.fetchall()


class DbConnectionWrapper:
    def __init__(self, raw_conn, use_pg):
        self._conn = raw_conn
        self._use_pg = use_pg

    def cursor(self):
        return DbCursorWrapper(self._conn.cursor(), self._use_pg)

    def read_sql(self, sql, params=None):
        adapted = sql.replace("?", "%s") if self._use_pg else sql
        if self._use_pg:
            return pd.read_sql_query(adapted, self._conn, params=params)
        return pd.read_sql_query(adapted, self._conn, params=params or ())

    def commit(self):
        self._conn.commit()

    def close(self):
        self._conn.close()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        if exc_type is None:
            self._conn.commit()
        else:
            self._conn.rollback()
        self._conn.close()


def get_conn():
    db_url = get_database_url()
    if db_url:
        if psycopg2 is None:
            raise RuntimeError(
                "Nedostaje paket 'psycopg2-binary'. Dodaj 'psycopg2-binary' u requirements.txt."
            )
        conn = psycopg2.connect(db_url)
        return DbConnectionWrapper(conn, use_pg=True)

    conn = sqlite3.connect(DB_PATH)
    return DbConnectionWrapper(conn, use_pg=False)


# --- PRIJAVA LOZINKOM ---
def provjeri_lozinku():
    lozinka_konf = get_secret_value("APP_PASSWORD")
    if not lozinka_konf:
        return True

    if st.session_state.get("prijavljen"):
        return True

    st.markdown("### 🔐 Prijava u aplikaciju salona")
    st.caption("Unesi lozinku za pristup terminima i cjeniku.")

    with st.form("forma_prijava"):
        unesena = st.text_input("Lozinka", type="password")
        potvrdi = st.form_submit_button("Prijavi se", use_container_width=True)

        if potvrdi:
            if unesena == str(lozinka_konf):
                st.session_state.prijavljen = True
                st.rerun()
            else:
                st.error("Pogrešna lozinka.")

    return False


# --- FORMATIRANJE DATUMA I CIJENA ---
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


def format_eur(iznos):
    if iznos is None or pd.isna(iznos):
        return "—"
    return f"{float(iznos):.2f} €"


def format_sidrena_oznaka(sidrena_cijena, datum_sidra):
    oznaka_datuma = format_datum_hr(datum_sidra)
    if sidrena_cijena is None or pd.isna(sidrena_cijena):
        return f"Cijena na dan {oznaka_datuma}: nije unesena"
    return f"Cijena na dan {oznaka_datuma}: {float(sidrena_cijena):.2f} €"


# --- LOGIKA BAZE PODATAKA ---
def init_db():
    use_pg = is_postgres()
    with get_conn() as conn:
        c = conn.cursor()
        if use_pg:
            c.execute(
                """CREATE TABLE IF NOT EXISTS klijenti (
                    id SERIAL PRIMARY KEY,
                    ime TEXT,
                    telefon TEXT,
                    usluga TEXT,
                    datum TEXT,
                    kraj_termina TEXT,
                    status INTEGER DEFAULT 0
                )"""
            )
            c.execute(
                "ALTER TABLE klijenti ADD COLUMN IF NOT EXISTS kraj_termina TEXT"
            )
            c.execute(
                "ALTER TABLE klijenti ADD COLUMN IF NOT EXISTS status INTEGER DEFAULT 0"
            )

            c.execute(
                """CREATE TABLE IF NOT EXISTS cjenik (
                    usluga TEXT PRIMARY KEY,
                    cijena DOUBLE PRECISION,
                    sidrena_cijena DOUBLE PRECISION,
                    datum_sidra TEXT DEFAULT '2026-09-10'
                )"""
            )
            c.execute(
                "ALTER TABLE cjenik ADD COLUMN IF NOT EXISTS sidrena_cijena DOUBLE PRECISION"
            )
            c.execute(
                "ALTER TABLE cjenik ADD COLUMN IF NOT EXISTS datum_sidra TEXT DEFAULT '2026-09-10'"
            )
        else:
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


def dohvati_podatke():
    with get_conn() as conn:
        return conn.read_sql(
            """SELECT k.*, c.cijena, c.sidrena_cijena, c.datum_sidra
               FROM klijenti k 
               LEFT JOIN cjenik c ON k.usluga = c.usluga"""
        )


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


def izracunaj_slobodna_vremena(datum_obj, aktivni_df, edit_id):
    svi_slotovi_obj = generiraj_sve_slotove(datum_obj)
    zauzeti_za_dan = (
        aktivni_df[aktivni_df["datum"].astype(str).str.contains(str(datum_obj), na=False)]
        if not aktivni_df.empty
        else pd.DataFrame()
    )

    dostupna_vremena = []
    for slot in svi_slotovi_obj:
        je_zauzeto = False
        for _, r in zauzeti_za_dan.iterrows():
            try:
                if edit_id and r["id"] == edit_id:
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
    return dostupna_vremena


# --- UI POSTAVKE I RESPONZIVNI CSS ---
st.set_page_config(page_title="Salon Manager Pro", layout="wide")

st.markdown(
    """
    <style>
    .block-container {
        padding-top: 1.2rem;
        padding-bottom: 2.5rem;
    }
    .stButton > button {
        min-height: 2.6rem;
        border-radius: 0.55rem;
        font-weight: 500;
    }
    .termin-meta {
        color: #6b7280;
        font-size: 0.9rem;
    }
    .sidrena-tekst {
        color: #4b5563;
        font-size: 0.85rem;
        font-style: italic;
    }
    @media (max-width: 768px) {
        .block-container {
            padding-top: 0.8rem;
            padding-left: 0.75rem;
            padding-right: 0.75rem;
        }
        div[data-testid="stTabs"] button {
            padding-left: 0.55rem;
            padding-right: 0.55rem;
            font-size: 0.88rem;
        }
        .stButton > button {
            min-height: 2.9rem;
            width: 100%;
        }
    }
    </style>
    """,
    unsafe_allow_html=True,
)

if "prijavljen" not in st.session_state:
    st.session_state.prijavljen = False

if not provjeri_lozinku():
    st.stop()

try:
    init_db()
except Exception as ex:
    st.error(f"Greška pri spajanju na bazu podataka: {ex}")
    st.info(
        "Provjeri 'DATABASE_URL' u Streamlit Secretsima (ili u .streamlit/secrets.toml) i paket 'psycopg2-binary' u requirements.txt."
    )
    st.stop()

if "edit_id" not in st.session_state:
    st.session_state.edit_id = None
if "forma_ver" not in st.session_state:
    st.session_state.forma_ver = 0
if "mobile_form_open" not in st.session_state:
    st.session_state.mobile_form_open = False
if "status_poruka" not in st.session_state:
    st.session_state.status_poruka = None

col_naslov, col_odjava = st.columns([4, 1])
with col_naslov:
    st.markdown("### ✂️ Salon Manager Pro")
    if is_postgres():
        st.caption("☁️ Povezano s cloud bazom (PostgreSQL)")
    else:
        st.caption("💻 Lokalna baza (SQLite)")

with col_odjava:
    if get_secret_value("APP_PASSWORD") and st.button("Odjava", use_container_width=True):
        st.session_state.prijavljen = False
        st.session_state.edit_id = None
        st.rerun()

if st.session_state.status_poruka:
    st.success(st.session_state.status_poruka)
    st.session_state.status_poruka = None

svi_podaci = dohvati_podatke()
aktivni = svi_podaci[svi_podaci["status"] == 0].copy()
if not aktivni.empty:
    aktivni = aktivni.sort_values(by="datum")

with get_conn() as conn:
    popis_usluga = conn.read_sql(
        "SELECT usluga FROM cjenik ORDER BY usluga"
    )["usluga"].tolist()

# --- ZADANE VRIJEDNOSTI ZA UPIS / UREĐIVANJE TERMINA ---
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


def resetiraj_formu_i_zatvori(poruka=None):
    st.session_state.edit_id = None
    st.session_state.forma_ver += 1
    st.session_state.mobile_form_open = False
    if poruka:
        st.session_state.status_poruka = poruka
        st.toast(poruka, icon="✅")


def render_forma_termina(prefiks):
    ver = st.session_state.forma_ver
    edit_tag = st.session_state.edit_id or "new"

    if st.session_state.edit_id:
        st.info(f"Uređujete termin klijenta #{st.session_state.edit_id}")

    n_dat = st.date_input(
        "Datum termina",
        datum_def.date(),
        key=f"{prefiks}_dat_{ver}_{edit_tag}",
    )
    dostupna_vremena = izracunaj_slobodna_vremena(
        n_dat, aktivni, st.session_state.edit_id
    )
    trenutno_vrijeme_tekst = datum_def.strftime("%H:%M")
    if st.session_state.edit_id and trenutno_vrijeme_tekst not in dostupna_vremena:
        dostupna_vremena.append(trenutno_vrijeme_tekst)
        dostupna_vremena.sort()

    with st.form(f"forma_rezervacija_{prefiks}_{ver}_{edit_tag}"):
        n_ime = st.text_input(
            "Ime i prezime", value=ime_def, key=f"{prefiks}_ime_{ver}_{edit_tag}"
        )
        n_tel = st.text_input(
            "Telefon", value=tel_def, key=f"{prefiks}_tel_{ver}_{edit_tag}"
        )
        n_usl = st.selectbox(
            "Usluga",
            popis_usluga if popis_usluga else ["Šišanje"],
            index=popis_usluga.index(usl_def) if usl_def in popis_usluga else 0,
            key=f"{prefiks}_usl_{ver}_{edit_tag}",
        )

        if dostupna_vremena:
            n_vri = st.selectbox(
                "Dostupno vrijeme (08–16h)",
                dostupna_vremena,
                index=(
                    dostupna_vremena.index(trenutno_vrijeme_tekst)
                    if trenutno_vrijeme_tekst in dostupna_vremena
                    else 0
                ),
                key=f"{prefiks}_vri_{ver}_{edit_tag}",
            )
        else:
            n_vri = None
            st.warning("Nema slobodnih termina za odabrani datum.")

        n_trajanje = st.select_slider(
            "Trajanje (min)",
            options=[30, 60, 90, 120, 180],
            value=trajanje_def,
            key=f"{prefiks}_traj_{ver}_{edit_tag}",
        )

        if st.form_submit_button("💾 Spremi termin", use_container_width=True):
            if n_ime.strip() and n_tel.strip() and n_vri:
                start_dt = datetime.combine(
                    n_dat, datetime.strptime(n_vri, "%H:%M").time()
                )
                kraj_dt = start_dt + timedelta(minutes=n_trajanje)
                s_str = start_dt.strftime("%Y-%m-%d %H:%M")
                e_str = kraj_dt.strftime("%Y-%m-%d %H:%M")

                if kraj_dt.time() > datetime.strptime(
                    "16:00", "%H:%M"
                ).time() and kraj_dt.time() != datetime.strptime("00:00", "%H:%M").time():
                    st.error("❌ Termin izlazi iz radnog vremena (16:00)!")
                else:
                    ime_cisto = n_ime.strip()
                    with get_conn() as conn:
                        c = conn.cursor()
                        if st.session_state.edit_id:
                            c.execute(
                                "UPDATE klijenti SET ime=?, telefon=?, usluga=?, datum=?, kraj_termina=? WHERE id=?",
                                (
                                    ime_cisto,
                                    n_tel.strip(),
                                    n_usl,
                                    s_str,
                                    e_str,
                                    st.session_state.edit_id,
                                ),
                            )
                            poruka = f"Ažuriran termin za {ime_cisto} ({format_datum_hr(n_dat.strftime('%Y-%m-%d'))} u {n_vri})."
                        else:
                            c.execute(
                                "INSERT INTO klijenti (ime, telefon, usluga, datum, kraj_termina, status) VALUES (?,?,?,?,?,0)",
                                (ime_cisto, n_tel.strip(), n_usl, s_str, e_str),
                            )
                            poruka = f"Spremljen novi termin za {ime_cisto} ({format_datum_hr(n_dat.strftime('%Y-%m-%d'))} u {n_vri})."
                    resetiraj_formu_i_zatvori(poruka)
                    st.rerun()
            else:
                st.error("Ispuni ime, telefon i vrijeme.")

    if st.session_state.edit_id or st.session_state.mobile_form_open:
        if st.button(
            "✖️ Zatvori / Očisti",
            key=f"{prefiks}_zatvori_{ver}_{edit_tag}",
            use_container_width=True,
        ):
            resetiraj_formu_i_zatvori()
            st.rerun()

    return n_dat, dostupna_vremena


# Sidebar na širim ekranima
with st.sidebar:
    st.header("Uredi / Novi Termin")
    render_forma_termina("side")

tab1, tab2, tab3 = st.tabs(["📅 Aktivni", "✅ Obavljeni", "💰 Cjenik"])

# --- TAB 1: AKTIVNI TERMINI ---
with tab1:
    if st.session_state.edit_id:
        naslov_forme = f"✏️ Uređivanje termina #{st.session_state.edit_id}"
        forma_otvorena = True
    else:
        naslov_forme = "➕ Novi termin (brzi upis)"
        forma_otvorena = st.session_state.mobile_form_open

    with st.expander(naslov_forme, expanded=forma_otvorena):
        n_dat_mob, dostupna_mob = render_forma_termina("mob")

    with st.expander("🔍 Slobodni termini za odabrani dan", expanded=False):
        pregled_dat = st.date_input(
            "Datum za pregled slobodnih slotova",
            value=datum_def.date(),
            key="pregled_slobodno_dat",
        )
        slobodni_slotovi = izracunaj_slobodna_vremena(
            pregled_dat, aktivni, st.session_state.edit_id
        )
        if slobodni_slotovi:
            st.write(" ".join([f"`{s}`" for s in slobodni_slotovi]))
        else:
            st.warning("Nema slobodnih termina za odabrani dan.")

    st.subheader("📅 Aktivni termini")
    if not aktivni.empty:
        for _, red in aktivni.iterrows():
            with st.container(border=True):
                dan_str = format_datum_hr(siguran_split(red["datum"], 0))
                vri_str = f"{siguran_split(red['datum'], 1)} – {siguran_split(red['kraj_termina'], 1)}"
                sidrena_txt = format_sidrena_oznaka(
                    red.get("sidrena_cijena"), red.get("datum_sidra")
                )

                st.markdown(f"**{red['ime']}** · {red['usluga']}")
                st.markdown(
                    f"<div class='termin-meta'>📆 {dan_str} &nbsp;|&nbsp; ⏰ {vri_str} &nbsp;|&nbsp; 📞 {red['telefon']}</div>",
                    unsafe_allow_html=True,
                )
                st.markdown(
                    f"**💰 {format_eur(red['cijena'])}** &nbsp; <span class='sidrena-tekst'>({sidrena_txt})</span>",
                    unsafe_allow_html=True,
                )

                b1, b2, b3 = st.columns(3)
                if b1.button("✔️ Završi", key=f"ok_{red['id']}", use_container_width=True):
                    with get_conn() as conn:
                        conn.cursor().execute(
                            "UPDATE klijenti SET status=1 WHERE id=?",
                            (red["id"],),
                        )
                    st.rerun()
                if b2.button("📝 Uredi", key=f"ed_{red['id']}", use_container_width=True):
                    st.session_state.edit_id = red["id"]
                    st.session_state.mobile_form_open = True
                    st.rerun()
                if b3.button("🗑️ Obriši", key=f"dl_{red['id']}", use_container_width=True):
                    with get_conn() as conn:
                        conn.cursor().execute(
                            "DELETE FROM klijenti WHERE id=?", (red["id"],)
                        )
                    st.rerun()
    else:
        st.info("Nema aktivnih termina.")

# --- TAB 2: OBAVLJENI TERMINI ---
with tab2:
    st.subheader("📂 Obavljeni termini")
    prosli = svi_podaci[svi_podaci["status"] == 1]
    if not prosli.empty:
        st.metric(
            "Ukupno zarađeno (trenutna cijena)",
            f"{prosli['cijena'].fillna(0).sum():.2f} €",
        )
        for _, r_p in prosli.iterrows():
            with st.container(border=True):
                sidrena_p = format_sidrena_oznaka(
                    r_p.get("sidrena_cijena"), r_p.get("datum_sidra")
                )
                st.markdown(f"**{r_p['ime']}** · {r_p['usluga']}")
                st.markdown(
                    f"<div class='termin-meta'>🕒 {r_p['datum']} &nbsp;|&nbsp; 💰 {format_eur(r_p['cijena'])}</div>",
                    unsafe_allow_html=True,
                )
                st.markdown(
                    f"<div class='sidrena-tekst'>{sidrena_p}</div>",
                    unsafe_allow_html=True,
                )
    else:
        st.info("Arhiva je prazna.")

# --- TAB 3: CJENIK I SIDRENE CIJENE ---
with tab3:
    st.subheader("💰 Cjenik i sidrene cijene")
    st.caption(
        "Uz trenutnu cijenu prikazuje se i sidrena cijena na referentni dan (10.09.2026. za postojeće usluge, odnosno dan uvođenja usluge ako je uvedena nakon 10.09.2026.)."
    )

    with get_conn() as conn:
        df_c = conn.read_sql(
            """SELECT usluga, cijena, sidrena_cijena, COALESCE(datum_sidra, '2026-09-10') AS datum_sidra 
               FROM cjenik ORDER BY usluga"""
        )

    col_forma_c, col_popis_c = st.columns([1, 1.2])

    with col_forma_c:
        opcije_uredjivanja = ["➕ Nova usluga"] + df_c["usluga"].tolist()
        odabrano = st.selectbox(
            "Uredi postojeću uslugu ili dodaj novu", opcije_uredjivanja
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

            b_spremi, b_obrisi = st.columns(2)
            spremi_klik = b_spremi.form_submit_button(
                "💾 Spremi", use_container_width=True
            )
            obrisi_klik = b_obrisi.form_submit_button(
                "🗑️ Obriši",
                disabled=(odabrano == "➕ Nova usluga"),
                use_container_width=True,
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
                    st.success("Cjenik je spremljen.")
                    st.rerun()
                else:
                    st.error("Upiši naziv usluge.")

            if obrisi_klik and odabrano != "➕ Nova usluga":
                with get_conn() as conn:
                    conn.cursor().execute(
                        "DELETE FROM cjenik WHERE usluga=?", (odabrano,)
                    )
                st.success(f"Usluga '{odabrano}' je obrisana.")
                st.rerun()

    with col_popis_c:
        st.markdown("**Popis usluga**")
        if not df_c.empty:
            for _, r_c in df_c.iterrows():
                with st.container(border=True):
                    sidrena_c = format_sidrena_oznaka(
                        r_c["sidrena_cijena"], r_c["datum_sidra"]
                    )
                    st.markdown(f"**{r_c['usluga']}** — **{format_eur(r_c['cijena'])}**")
                    st.markdown(
                        f"<div class='sidrena-tekst'>{sidrena_c}</div>",
                        unsafe_allow_html=True,
                    )
        else:
            st.info("Cjenik je prazan.")