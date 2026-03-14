# -*- coding: utf-8 -*-
"""
Created on Thu Sep 22 13:41:49 2022

@author: LiliyaPetrushina
"""

import random
import json
import string
from itertools import cycle
import sys

ENCRYPT_KEY_LEN = 4
POS_LEN = 4
MAX_INT = 2147483647


class EncryptionService:

    @classmethod
    def encrypt(self, message, key):
        cryptedMessage = ''.join(chr(ord(c)^ord(k)) for c,k in zip(message, cycle(key)))
        return bytearray(cryptedMessage,'ascii')

    @classmethod
    def encrypt_json(self, json_array):
        encryption_key = ''.join(random.SystemRandom().choice(string.ascii_uppercase) for _ in range(ENCRYPT_KEY_LEN))
        encrypted = EncryptionService.encrypt(json_array, encryption_key)
        pos = random.randint(0, min(MAX_INT,len(encrypted) - 1))
        pos_bytearray = bytearray(pos.to_bytes(POS_LEN, sys.byteorder))
        b = bytearray()
        b.extend(map(ord, encryption_key))
        encrypted[pos:pos] = b
        encrypted[1:1] = pos_bytearray 
        return encrypted    

    @classmethod 
    def decrypt(self, encrypted_message, key):
        decrypted_message = ''.join(chr(c^ord(k)) for c,k in zip(encrypted_message, cycle(key)))
        return decrypted_message  

    @classmethod   
    def decrypt_json(self, encrypted_array):
        #get position of encryption key
        pos = int.from_bytes(encrypted_array[1:1+POS_LEN], byteorder='little')
        del encrypted_array[1:1+POS_LEN]
        #get decription key
        decrypt_key = encrypted_array[pos:pos+ENCRYPT_KEY_LEN].decode("ascii") 
        del encrypted_array[pos:pos+ENCRYPT_KEY_LEN]
        decrypted = EncryptionService.decrypt(encrypted_array, decrypt_key)
        return decrypted 