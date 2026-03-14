import logging
from os import mkdir
import os
from os.path import exists
import socket

from log.custom_file_handler import MyTimedRotatingFileHandler



format_value = '%(asctime)s - %(name)s -{} - %(process)d - [%(threadName)s - %(levelname)s - %(message)s'

logger = None
def getAppLogger():    
    global logger
    if logger:        
        return logger
    
    machine_name = socket.gethostname()

    #create a logger
    logger = logging.getLogger('mylogger')
    logger.setLevel(logging.ERROR)
    logger.setLevel(logging.WARNING)
    logger.setLevel(logging.INFO)
    logger.setLevel(logging.DEBUG)
    logger.propagate = False
    formatter = logging.Formatter(format_value.format(machine_name))

    log_dir = os.path.realpath(os.path.join(os.getcwd(),'..','data'))
    if not exists(log_dir):
        log_dir = os.path.realpath(os.path.join(os.getcwd(),'../..','data'))
    log_dir += '/logs'     
    #log_dir = os.path.realpath(os.path.join(os.getcwd(),'..','data','logs'))
    if not exists(log_dir):
        mkdir(log_dir)

    # File Handler
    #handler = MyTimedRotatingFileHandler('../data/logs/app_log')
    handler = MyTimedRotatingFileHandler(log_dir+'/app_log')

    handler.suffix = "%Y_%m_%d"   
    handler.setFormatter(formatter)
    logger.addHandler(handler)
    
    # Colored Console Handler
    ch = logging.StreamHandler()
    ch.setFormatter(CustomFormatter())
    logger.addHandler(ch)
    
    #sql alchemy loggin
    sql_logger = logging.getLogger('sqlalchemy.engine')
    sql_logger.setLevel(logging.WARNING)
    sql_logger.addHandler(handler)
    sql_logger.addHandler(ch)

    azure_logger = logging.getLogger('azure')
    azure_logger.setLevel(logging.WARNING)
    sql_logger.addHandler(handler)
    sql_logger.addHandler(ch)

    return logger

class CustomFormatter(logging.Formatter):

    grey = "\x1b[38;20m"
    yellow = "\x1b[33;20m"
    red = "\x1b[31;20m"
    bold_red = "\x1b[31;1m"
    reset = "\x1b[0m"
    format = format_value

    FORMATS = {
        logging.DEBUG: grey + format + reset,
        logging.INFO: grey + format + reset,
        logging.WARNING: yellow + format + reset,
        logging.ERROR: red + format + reset,
        logging.CRITICAL: bold_red + format + reset
    }

    def format(self, record):
        log_fmt = self.FORMATS.get(record.levelno)
        formatter = logging.Formatter(log_fmt)
        return formatter.format(record)