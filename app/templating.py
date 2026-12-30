from fastapi.templating import Jinja2Templates
from app.services import identitas_pasien
from app.services.kunjungan import sebagai_utc
from app.services.laboratorium import teks_rujukan_lab, bagian_hasil_lab, catatan_hasil_lab
from app.utils.tiptap_renderer import tiptap_to_html

templates = Jinja2Templates(directory="app/templates")
templates.env.filters["tiptap_html"] = tiptap_to_html
templates.env.filters["sebagai_utc"] = sebagai_utc
templates.env.filters["teks_rujukan_lab"] = teks_rujukan_lab
templates.env.filters["bagian_hasil_lab"] = bagian_hasil_lab
templates.env.filters["catatan_hasil_lab"] = catatan_hasil_lab
templates.env.globals["identitas_pasien"] = identitas_pasien

# Preline's shipped presets. Cashmere remains the initial SIMRZ theme.
TEMA_PRELINE = {
    "theme-default": "Default",
    "theme-harvest": "Harvest",
    "theme-retro": "Retro",
    "theme-ocean": "Ocean",
    "theme-autumn": "Autumn",
    "theme-moon": "Moon",
    "theme-bubblegum": "Bubblegum",
    "theme-cashmere": "Cashmere",
    "theme-olive": "Olive",
}


def tema_preline(request):
    tema = request.cookies.get("simrz_theme")
    return tema if tema in TEMA_PRELINE else "theme-cashmere"


templates.env.globals.update(tema_preline=tema_preline, daftar_tema_preline=TEMA_PRELINE)
