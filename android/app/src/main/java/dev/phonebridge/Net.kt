package dev.phonebridge

import android.util.Log
import java.io.DataInputStream
import java.net.InetAddress
import java.net.InetSocketAddress
import java.net.ServerSocket
import java.net.Socket
import java.security.MessageDigest

const val TAG = "PhoneBridge"
const val CONTROL_PORT = 27183
const val AUDIO_PORT = 27184
const val VIDEO_PORT = 27185

/** Server socket reachable only from this device (and from the PC through `adb forward`). */
fun loopbackServer(port: Int): ServerSocket = ServerSocket().apply {
    reuseAddress = true
    bind(InetSocketAddress(InetAddress.getByName("127.0.0.1"), port), 2)
}

fun tokenMatches(expected: String, given: String?): Boolean {
    if (expected.isEmpty() || given == null) return false
    return MessageDigest.isEqual(expected.toByteArray(), given.toByteArray())
}

/** Stream sockets start with: "PBTK", u16 length, token bytes. Returns false (and logs) on anything else. */
fun readStreamToken(s: Socket, expected: String): Boolean = try {
    s.soTimeout = 5000
    val inp = DataInputStream(s.getInputStream())
    val magic = ByteArray(4).also { inp.readFully(it) }
    val len = inp.readUnsignedShort()
    if (String(magic) != "PBTK" || len > 256) false
    else {
        val tok = ByteArray(len).also { inp.readFully(it) }
        s.soTimeout = 0
        tokenMatches(expected, String(tok))
    }
} catch (e: Exception) {
    Log.w(TAG, "token read failed: ${e.message}"); false
}

fun closeQuietly(s: java.io.Closeable?) { try { s?.close() } catch (_: Exception) {} }

/** Runs `accept()` forever on a daemon thread, handing each socket to [onClient]. */
fun acceptLoop(name: String, port: Int, running: () -> Boolean, onClient: (Socket) -> Unit): ServerSocket {
    val server = loopbackServer(port)
    Thread({
        while (running()) {
            try {
                val s = server.accept()
                s.tcpNoDelay = true
                Thread({ onClient(s) }, "$name-client").apply { isDaemon = true }.start()
            } catch (e: Exception) {
                if (running()) Log.w(TAG, "$name accept: ${e.message}")
            }
        }
    }, name).apply { isDaemon = true }.start()
    return server
}
