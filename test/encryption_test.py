# -*- coding: utf-8 -*-
"""
Created on Wed Sep 14 22:00:49 2022

@author: LiliyaPetrushina
"""

import random
import json
import string
from itertools import cycle
import sys
import binascii

ENCRYPT_KEY_LEN = 4
POS_LEN = 4
MAX_INT = 2147483647

def add_file_id(json_data,file_id_string):
    out_json = []
    file_id = {'file_id': file_id_string}
    out_json.append(file_id)
    out_json.append(json_data)
    return out_json

def calculate_crc(json_data): 
    return hex(binascii.crc32(json_data.encode('ascii')))
    #hex(zlib.crc32(b(json_data)) & 0xffffffff)


def encrypt(message,key):
    cryptedMessage = ''.join(chr(ord(c)^ord(k)) for c,k in zip(message, cycle(key)))
    return bytearray(cryptedMessage,'ascii')

def encrypt_json(json_array):
    encryption_key = ''.join(random.SystemRandom().choice(string.ascii_uppercase) for _ in range(ENCRYPT_KEY_LEN))
    encrypted = encrypt(json_array, encryption_key)
    pos = random.randint(0, min(MAX_INT,len(encrypted) - 1))
    pos_bytearray = bytearray(pos.to_bytes(POS_LEN, sys.byteorder))
    b = bytearray()
    b.extend(map(ord, encryption_key))
    encrypted[pos:pos] = b
    encrypted[1:1] = pos_bytearray 
    return encrypted    

def decrypt(encrypted_message,key):
    decrypted_message = ''.join(chr(c^ord(k)) for c,k in zip(encrypted_message, cycle(key)))
    return decrypted_message  
    
def decrypt_json(encrypted_array):
    #get position of encryption key
    pos = int.from_bytes(encrypted_array[1:1+POS_LEN], byteorder='little')
    del encrypted_array[1:1+POS_LEN]
    #get decription key
    decrypt_key = encrypted_array[pos:pos+ENCRYPT_KEY_LEN].decode("ascii") 
    del encrypted_array[pos:pos+ENCRYPT_KEY_LEN]
    decrypted = decrypt(encrypted_array,decrypt_key)
    return decrypted    


def main():
    INPUT_FILE = r'd:\Data\PhoenixOnDemandTest\example3.json'
    OUTPUT_FILE = r'd:\Data\PhoenixOnDemandTest\example3.encrypted.json'
    DECRYPTED_FILE = r'd:\Data\PhoenixOnDemandTest\example3.decrypted.json'
    file_id_string = "00e440c2-33a7-11ed-8fde-d71755e8c0fb"
    with open(INPUT_FILE, 'r') as myfile:
        data=myfile.read()
    json_data = json.loads(data)
    json_data = add_file_id(json_data,file_id_string)
    json_array = json.dumps(json_data)
    
    crc = calculate_crc(json_array)

    encrypted = encrypt_json(json_array)
    newFile = open(OUTPUT_FILE,"wb")
    newFile.write(encrypted)
    newFile.close()
    
    decrypted = decrypt_json(encrypted)

    new_crc = calculate_crc(decrypted)  
    
    assert crc == new_crc

    newFile2 =  open(DECRYPTED_FILE, "w")
    newFile2.write(decrypted)
    newFile2.close()    
    
if __name__ == "__main__":
    main()    

