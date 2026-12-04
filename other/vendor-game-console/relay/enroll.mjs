import {fileURLToPath} from 'node:url';
import {deviceConfig} from './device.mjs';
console.log(deviceConfig(fileURLToPath(new URL('../instance/',import.meta.url))).digest);
