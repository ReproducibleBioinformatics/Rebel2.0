import logging
from dataclasses import dataclass


class CustomFormatter(logging.Formatter):
    """Custom Formatter to add colors based on log levels and RGB tuples.

    Attributes:
        GREY (str): ANSI escape code for grey.
        YELLOW (str): ANSI escape code for yellow.
        RED (str): ANSI escape code for red.
        BOLD_RED (str): ANSI escape code for bold red.
        WHITE (str): ANSI escape code for white.
        RESET (str): ANSI escape code to reset formatting.
    """

    GREY = "\x1b[38;5;244m"
    YELLOW = "\x1b[33m"
    RED = "\x1b[31m"
    BOLD_RED = "\x1b[31;1m"
    WHITE = "\x1b[37m"
    RESET = "\x1b[0m"

    def __init__(self, name, rgb_tuple):
        """Initializes the formatter with a specific name and RGB color.

        Args:
            name (str): The name to be displayed in the logs.
            rgb_tuple (tuple): A tuple of (int, int, int) representing RGB.
        """
        name_color_code = self.__rgb_to_ansi(rgb_tuple)
        self.name_part = f"{name_color_code}{name}{self.RESET}"
        super().__init__()

    def __rgb_to_ansi(self, rgb):
        """Converts an (r, g, b) tuple to a 24-bit ANSI escape sequence.

        Args:
            rgb (tuple): A tuple of (r, g, b) integers.

        Returns:
            str: The ANSI escape sequence string.
        """
        r, g, b = rgb
        return f"\x1b[38;2;{r};{g};{b}m"

    def format(self, record):
        """Formats the log record with level-specific colors.

        Args:
            record (logging.LogRecord): The log record to format.

        Returns:
            str: The formatted log message string.
        """
        log_colors = {
            logging.DEBUG: self.GREY,
            logging.INFO: self.WHITE,
            logging.WARNING: self.YELLOW,
            logging.ERROR: self.RED,
            logging.CRITICAL: self.BOLD_RED,
        }

        level_color = log_colors.get(record.levelno, self.WHITE)
        format_str = f"{self.name_part} - {level_color}%(message)s{self.RESET}"

        formatter = logging.Formatter(format_str)
        return formatter.format(record)


def get_custom_logger(name, rgb_tuple=(255, 255, 255)):
    """Creates and configures a logger with a custom color formatter.

    Args:
        name (str): The name of the logger.
        rgb_tuple (tuple, optional): RGB color for the name. Defaults to white.

    Returns:
        logging.Logger: The configured logger instance.
    """
    logger = logging.getLogger(name)
    logger.setLevel(logging.DEBUG)

    if not logger.handlers:
        ch = logging.StreamHandler()
        ch.setFormatter(CustomFormatter(name, rgb_tuple))
        logger.addHandler(ch)

    return logger


@dataclass
class CustomLogger:
    """A collection of custom loggers for different system components.

    Attributes:
        freeze (logging.Logger): Logger for general 'rebel-freeze' logic.
        python (logging.Logger): Logger for Python-specific operations.
        apt (logging.Logger): Logger for package management operations.
        bootstrap (logging.Logger): Logger for general 'rebel-bootstrap' logic.
    """

    freeze: logging.Logger
    python: logging.Logger
    apt: logging.Logger
    bootstrap: logging.Logger


RebelLogger = CustomLogger(
    freeze=get_custom_logger("rebel-freeze", (28, 96, 230)),
    python=get_custom_logger("python", (247, 201, 62)),
    apt=get_custom_logger("apt", (214, 70, 79)),
    bootstrap=get_custom_logger("rebel-bootstrap", (91, 57, 123)),
)
