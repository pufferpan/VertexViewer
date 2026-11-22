"""Small, theme-aware improvements to hierarchy and viewport workspace density."""
from app.fluent_api import isDarkTheme


def apply_studio_theme(window):
    dark = isDarkTheme()
    panel, border, ink, muted, accent = (
        ('#202d3d', '#35465c', '#edf4ff', '#afbed0', '#82c9fa') if dark else
        ('#eef5fc', '#cedbe8', '#203348', '#586d81', '#086baf'))
    previous = getattr(window, '_studio_base_style', None)
    if previous is None:
        previous = window.styleSheet()
        window._studio_base_style = previous
    window.setStyleSheet(previous + f'''
        QFrame#characterBanner {{ background: {panel}; border: 1px solid {border};
            border-radius: 12px; padding: 12px; }}
        QLabel#studioEyebrow {{ color: {accent}; font-size: 10px; font-weight: 700; letter-spacing: 2px; }}
        QLabel#studioTitle {{ color: {ink}; font-size: 25px; font-weight: 650; }}
        QLabel#studioSubtitle {{ color: {muted}; font-size: 12px; }}
        QLabel#studioBadge {{ color: {accent}; background: transparent; padding: 8px; }}
        QWidget#libraryToolbar {{ border-bottom: 1px solid {border}; }}
        QSplitter::handle {{ background: transparent; width: 6px; }}
        QSplitter::handle:hover {{ background: {border}; }}
        QTableWidget {{ border-radius: 8px; gridline-color: {border}; }}
        QTableWidget::item {{ padding: 7px 6px; }}
    ''')
