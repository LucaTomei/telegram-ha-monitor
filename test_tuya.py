
import tinytuya

# Connect to Device
d = tinytuya.OutletDevice(
    dev_id='80241621840d8e4b5376',
    #address='192.168.178.41',   
    address='w7qatt2nfzow8dia.myfritz.net',   
    local_key='zndt}idk:Y#lF9yq', 
    version=3.1)

# Get Status
data = d.status() 
d.turn_off(switch=2)  
print('set_status() result %r' % data)
