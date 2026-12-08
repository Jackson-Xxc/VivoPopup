"""Read and set the paired TWS 5's noise control over its GAIA GATT service."""
import asyncio
from uuid import UUID
from winrt.windows.devices.bluetooth import BluetoothLEDevice
from winrt.windows.devices.bluetooth.genericattributeprofile import (
    GattClientCharacteristicConfigurationDescriptorValue as Cccd, GattWriteOption)
from winrt.windows.storage.streams import Buffer

MODES = {0: '降噪', 2: '通透', 1: '关闭'}


async def noise_mode(address, requested=None):
    if requested is not None and requested not in MODES:
        raise ValueError('无效的降噪模式')
    device = await BluetoothLEDevice.from_bluetooth_address_async(int.from_bytes(address, 'big'))
    if device is None:
        raise ConnectionError('请先连接耳机')
    service = rx = token = None
    inbox = asyncio.Queue()
    loop = asyncio.get_running_loop()
    try:
        services = await device.get_gatt_services_for_uuid_async(UUID('00001100-d102-11e1-9b23-00025b00a5a5'))
        if services.status or not services.services:
            raise ConnectionError('耳机控制服务不可用')
        service = services.services[0]
        result = await service.get_characteristics_async()
        chars = {str(c.uuid)[:8]: c for c in result.characteristics}
        tx, rx = chars['00001101'], chars['00001102']
        def receive(sender, args):
            loop.call_soon_threadsafe(inbox.put_nowait, bytes(args.characteristic_value))
        token = rx.add_value_changed(receive)
        status = await rx.write_client_characteristic_configuration_descriptor_async(Cccd.NOTIFY)
        if status:
            raise ConnectionError('耳机未开启状态通知')

        async def exchange(header, payload=b''):
            data = bytes.fromhex(header) + payload
            buf = Buffer(len(data))
            buf.length = len(data)
            memoryview(buf)[:] = data
            status = await tx.write_value_with_option_async(buf, GattWriteOption.WRITE_WITHOUT_RESPONSE)
            if status:
                raise ConnectionError('蓝牙写入失败')
            expected = data[:2] + bytes([data[2] | 128, data[3]])
            async with asyncio.timeout(4):
                while True:
                    reply = await inbox.get()
                    if reply[:4] == expected and len(reply) >= 5:
                        if reply[4]:
                            raise ConnectionError('耳机拒绝了请求')
                        return reply[5:]

        await exchange('000a0300')
        if requested is not None:
            await exchange('001b0130', bytes((requested, 3, 1)))
        reply = await exchange('001b0230', b'\x00')
        if not reply or reply[0] not in MODES:
            raise ConnectionError('耳机返回未知模式')
        return reply[0]
    finally:
        if token is not None:
            try:
                await asyncio.wait_for(rx.write_client_characteristic_configuration_descriptor_async(Cccd.NONE),1.5)
            except (OSError,TimeoutError):
                pass
            rx.remove_value_changed(token)
        if service:
            service.close()
        device.close()
