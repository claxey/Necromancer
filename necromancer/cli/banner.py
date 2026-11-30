"""The start-up banner: the logo art from `logo.txt`, framed with the project name.

The frame is drawn here rather than copied, so its edges always line up. If the output
stream can't encode the box-drawing characters (for example, redirected output on
Windows), an ASCII frame is used instead.
"""

import sys
from typing import Any, TextIO

from rich.console import Console
from rich.text import Text

# The art from logo.txt, unchanged apart from trailing spaces.
LOGO_ART = r"""
                           #############
                     ###################
               ########################
          #######################
      #####################      #######
   ###################     ############         #####
    #############     ############     ############
     #######     ############     ##############
       #    ############     ###############
         ##########     #################
         #####     #################     ####
              #################   #   ##   ###
         ################     ####   ####   ###
      #############      #########  ######  ####
   #########           ##########   #####   #########
              #######   ##########  ####   ##############
            ###########   ########        ###################
            #############   #########  ########################
            ###############   ####################################
             ###############  ######################################
              ############## #########################################
               #############  #########################################
         #####    ###########  ############                    ##########
      ##########    ##########    ####                              ######
       #############   #########                                        ###
         ##############    #######
       #    ################    ##
      #####    #################
     #########    ####################
    #############     ################
    #################     #############
   #######################     ########
   ############################     #####
""".strip("\n").splitlines()

TITLE = "N E C R O M A N C E R"
TAGLINE = "MAKE THE DEAD RISE"
FRAME_INNER_WIDTH = 44

# Colours: the art fades from ectoplasm green at the top to necromancer purple at the
# bottom; the frame border uses the purple, the title the green.
GRADIENT_TOP = (57, 255, 20)
GRADIENT_BOTTOM = (138, 43, 226)
TITLE_STYLE = "bold #39ff14"
TAGLINE_STYLE = "italic #b388ff"

UNICODE_FRAME = {"tl": "╔", "tr": "╗", "bl": "╚", "br": "╝", "h": "═", "v": "║", "dash": "—"}
ASCII_FRAME = {"tl": "+", "tr": "+", "bl": "+", "br": "+", "h": "=", "v": "|", "dash": "--"}


def can_encode(text: str, stream: TextIO) -> bool:
    encoding = getattr(stream, "encoding", None) or "ascii"
    try:
        text.encode(encoding)
    except (UnicodeEncodeError, LookupError):
        return False
    return True


def frame_lines(unicode: bool = True) -> list[str]:
    """The framed title block, every line the same width."""
    c = UNICODE_FRAME if unicode else ASCII_FRAME
    width = FRAME_INNER_WIDTH
    tagline = f"{c['dash']} {TAGLINE} {c['dash']}"
    return [
        c["tl"] + c["h"] * width + c["tr"],
        c["v"] + TITLE.center(width) + c["v"],
        c["v"] + " " * width + c["v"],
        c["v"] + tagline.center(width) + c["v"],
        c["bl"] + c["h"] * width + c["br"],
    ]


def render_banner(unicode: bool = True) -> str:
    """The logo art followed by the frame, centred under the art."""
    art = [line.rstrip() for line in LOGO_ART]
    frame = frame_lines(unicode)
    art_width = max(len(line) for line in art)
    indent = " " * max(0, (art_width - len(frame[0])) // 2)
    return "\n".join(["", *art, "", *(indent + line for line in frame), ""])


def _hex(rgb: tuple[int, int, int]) -> str:
    return "#{:02x}{:02x}{:02x}".format(*rgb)


def gradient(steps: int) -> list[str]:
    """`steps` colours blended evenly from GRADIENT_TOP to GRADIENT_BOTTOM."""
    if steps <= 1:
        return [_hex(GRADIENT_TOP)]
    (r1, g1, b1), (r2, g2, b2) = GRADIENT_TOP, GRADIENT_BOTTOM
    colours = []
    for i in range(steps):
        t = i / (steps - 1)
        colours.append(_hex((round(r1 + (r2 - r1) * t), round(g1 + (g2 - g1) * t),
                             round(b1 + (b2 - b1) * t))))
    return colours


def styled_banner(unicode: bool = True) -> Text:
    """The banner as styled Rich text: a green-to-purple gradient art and a purple frame."""
    art = [line.rstrip() for line in LOGO_ART]
    frame = frame_lines(unicode)
    art_width = max(len(line) for line in art)
    indent = " " * max(0, (art_width - len(frame[0])) // 2)

    text = Text("\n")
    for line, colour in zip(art, gradient(len(art)), strict=True):
        text.append(line, style=f"bold {colour}")
        text.append("\n")
    text.append("\n")

    border = f"bold {_hex(GRADIENT_BOTTOM)}"
    middle_styles = [TITLE_STYLE, "", TAGLINE_STYLE]
    for i, line in enumerate(frame):
        text.append(indent)
        if i in (0, len(frame) - 1):
            text.append(line, style=border)
        else:
            text.append(line[0], style=border)
            text.append(line[1:-1], style=middle_styles[i - 1])
            text.append(line[-1], style=border)
        text.append("\n")
    return text


def print_banner(stream: TextIO | None = None, **console_options: Any) -> None:
    """Print the banner in colour where the terminal supports it.

    Rich picks the colour depth (24-bit, 256, or 16 colours) and leaves colour out when
    the stream isn't a terminal or NO_COLOR is set. An ASCII frame is used if the stream
    can't encode the box characters.
    """
    stream = stream or sys.stderr
    unicode = can_encode("".join(UNICODE_FRAME.values()), stream)
    console = Console(file=stream, highlight=False, soft_wrap=True, **console_options)
    console.print(styled_banner(unicode=unicode))
