# bort_theme.py
"""
BortVPN — Official Bort Design System
Framework-independent theme configuration.
"""

# Brand identity
APP_NAME = "BortVPN"

# Bort color palette
COLORS = {
    "background": "#0B0D14",
    "surface": "#121725",
    "surface_hover": "#1A2233",
    "surface_active": "#222D42",

    "primary": "#5865F2",
    "primary_hover": "#7180FF",

    "cyan": "#35D6F2",
    "purple": "#985EFF",

    "text": "#F4F6FF",
    "text_secondary": "#A0A9BF",
    "text_muted": "#69758D",

    "border": "#252F43",
    "success": "#35D69A",
    "warning": "#F5BE55",
    "error": "#F16C83",
}

# Gradients (start and end colors)
GRADIENTS = {
    "brand": ("#5865F2", "#35D6F2"),
    "purple": ("#5865F2", "#985EFF"),
    "background": ("#0B0D14", "#121725"),
}

# Typography
FONTS = {
    "family": "Inter",
    "fallback": "Segoe UI",
    "heading": 30,
    "subheading": 20,
    "body": 14,
    "small": 12,
    "button": 14,
}

# UI dimensions
SIZES = {
    "radius_small": 6,
    "radius_medium": 10,
    "radius_large": 16,
    "radius_card": 18,

    "spacing_small": 8,
    "spacing_medium": 16,
    "spacing_large": 24,
    "spacing_xlarge": 32,

    "button_height": 42,
    "input_height": 42,
    "sidebar_width": 240,
}

# Component styles
COMPONENTS = {
    "button": {
        "background": COLORS["primary"],
        "foreground": COLORS["text"],
        "hover": COLORS["primary_hover"],
        "radius": SIZES["radius_medium"],
    },
    "secondary_button": {
        "background": COLORS["surface_active"],
        "foreground": COLORS["text"],
        "hover": COLORS["surface_hover"],
        "radius": SIZES["radius_medium"],
    },
    "card": {
        "background": COLORS["surface"],
        "border": COLORS["border"],
        "radius": SIZES["radius_card"],
    },
    "input": {
        "background": COLORS["surface"],
        "foreground": COLORS["text"],
        "border": COLORS["border"],
        "focus": COLORS["cyan"],
        "radius": SIZES["radius_medium"],
    },
}

# Theme metadata
THEME = {
    "name": "Bort Dark",
    "version": "1.0.0",
    "mode": "dark",
    "colors": COLORS,
    "gradients": GRADIENTS,
    "fonts": FONTS,
    "sizes": SIZES,
    "components": COMPONENTS,
}


def get_color(name: str) -> str:
    """Get a color by its name."""
    return COLORS[name]


def get_component(name: str) -> dict:
    """Get a component's style configuration."""
    return COMPONENTS[name]


def get_theme() -> dict:
    """Return the complete theme configuration."""
    return THEME.copy()


if __name__ == "__main__":
    print(f"{APP_NAME} Theme v{THEME['version']}")
    print(f"Theme: {THEME['name']}")
    print(f"Available colors: {', '.join(COLORS.keys())}")
