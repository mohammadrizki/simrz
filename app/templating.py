from fastapi.templating import Jinja2Templates
from app.services import identitas_pasien
from app.services.kunjungan import sebagai_utc
from app.utils.tiptap_renderer import tiptap_to_html

templates = Jinja2Templates(directory="app/templates")
templates.env.filters["tiptap_html"] = tiptap_to_html
templates.env.filters["sebagai_utc"] = sebagai_utc
templates.env.globals["identitas_pasien"] = identitas_pasien
