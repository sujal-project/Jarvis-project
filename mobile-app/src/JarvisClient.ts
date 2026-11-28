import { io, Socket } from 'socket.io-client';
import type { Creds } from './Device';

export function connectToJarvis(brainUrl: string, creds: Creds): Socket {
  const socket = io(brainUrl, {
    // This phone's own secret (and its id) if it is paired; otherwise the shared secret baked into the app.
    extraHeaders: { 'X-Brain-Secret': creds.secret, ...(creds.deviceId ? { 'X-Device-Id': creds.deviceId } : {}) },
    // Some transports ignore custom headers, so send the same identity in the Socket.IO auth payload too. The server accepts either one.
    auth: { secret: creds.secret, ...(creds.deviceId ? { device_id: creds.deviceId } : {}) }
  });

  socket.on('connect', () => {
    socket.emit('register', { room: 'phone', device_id: creds.deviceId, name: creds.name });
  });

  return socket;
}
