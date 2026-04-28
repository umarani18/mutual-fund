"""Utility functions and logger setup"""

import logging
import sys


import os
import sys
import logging

def setup_logger(name: str = None) -> logging.Logger:
    """Setup and return a logger instance. If name is None, configures the root logger."""
    
    # Get log level from environment or default to INFO
    log_level_str = os.getenv("LOG_LEVEL", "INFO").upper()
    log_level = getattr(logging, log_level_str, logging.INFO)
    
    # Configure the root logger
    root_logger = logging.getLogger()
    root_logger.setLevel(log_level)
    
    # Forcefully remove existing handlers to ensure our settings take precedence
    for handler in root_logger.handlers[:]:
        root_logger.removeHandler(handler)
        
    # Create console handler using stderr (unbuffered and reliable in CMD)
    console_handler = logging.StreamHandler(sys.stderr)
    console_handler.setLevel(log_level)
    
    # Formatter
    formatter = logging.Formatter(
        '%(asctime)s - %(name)s - %(levelname)s - %(message)s'
    )
    console_handler.setFormatter(formatter)
    
    # Add handler to root logger
    root_logger.addHandler(console_handler)
    
    # Get the requested logger
    logger = logging.getLogger(name)
    logger.setLevel(log_level)
    
    # Ensure logs propagate to root
    if name:
        logger.propagate = True
        
    return logger
