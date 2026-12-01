from markupsafe import Markup, escape

def render_tiptap_node(node: dict) -> str:
    if not isinstance(node, dict):
        return ""

    node_type = node.get("type", "")
    content = node.get("content", [])
    children_html = "".join(render_tiptap_node(child) for child in content)

    if node_type == "doc":
        return children_html
    elif node_type == "paragraph":
        return f"<p>{children_html or '<br>'}</p>"
    elif node_type == "heading":
        level = min(max(int(node.get("attrs", {}).get("level", 3)), 1), 6)
        return f"<h{level}>{children_html}</h{level}>"
    elif node_type == "bulletList":
        return f"<ul>{children_html}</ul>"
    elif node_type == "orderedList":
        return f"<ol>{children_html}</ol>"
    elif node_type == "listItem":
        return f"<li>{children_html}</li>"
    elif node_type == "blockquote":
        return f"<blockquote>{children_html}</blockquote>"
    elif node_type == "hardBreak":
        return "<br>"
    elif node_type == "parameterPenunjang":
        attrs = node.get("attrs") or {}
        return f'<span class="tag-penunjang">{escape(attrs.get("nama", ""))}</span>'
    elif node_type == "text":
        # Escape teks mentah terlebih dahulu demi keamanan (mencegah XSS)
        text_html = str(escape(node.get("text", "")))
        for mark in node.get("marks", []):
            mark_type = mark.get("type")
            if mark_type == "bold":
                text_html = f"<strong>{text_html}</strong>"
            elif mark_type == "italic":
                text_html = f"<em>{text_html}</em>"
            elif mark_type == "underline":
                text_html = f"<u>{text_html}</u>"
            elif mark_type == "strike":
                text_html = f"<s>{text_html}</s>"
            elif mark_type == "code":
                text_html = f"<code>{text_html}</code>"
        return text_html

    return children_html

def tiptap_to_html(doc_json: dict | None) -> Markup:
    if not doc_json:
        return Markup("<p class='text-gray-400 italic'>Catatan kosong</p>")
    return Markup(render_tiptap_node(doc_json))
