package org.theforge.app

import androidx.compose.foundation.Image
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.launch

/**
 * First run, for someone using their own Forge.
 *
 * One job: find out where their Forge is, and prove it can be reached before
 * letting them past. Testing here rather than at sign-in means a wrong address
 * says "wrong address" instead of "wrong password".
 */
@Composable
fun SetupScreen(onReady: () -> Unit) {
    var host by remember { mutableStateOf("") }
    var port by remember { mutableStateOf("7860") }
    var busy by remember { mutableStateOf(false) }
    var problem by remember { mutableStateOf<String?>(null) }
    val scope = rememberCoroutineScope()

    // A phone in landscape has very little height once the keyboard is up.
    val short = LocalConfiguration.current.screenHeightDp < 500

    fun normalise(raw: String): String {
        var h = raw.trim().trimEnd('/')
        if (h.isEmpty()) return ""
        if (!h.startsWith("http://") && !h.startsWith("https://")) h = "http://$h"
        // Only bolt the port on when one was not typed as part of the address.
        val afterScheme = h.substringAfter("://")
        if (!afterScheme.contains(':') && port.isNotBlank()) h = "$h:${port.trim()}"
        return h
    }

    fun test() {
        val url = normalise(host)
        if (url.isEmpty()) { problem = "Type the address of the PC running the Forge."; return }
        busy = true
        problem = null
        scope.launch {
            val previous = Session.host
            Session.host = url
            try {
                // Any answer at all proves the address is right. A 401 here is a
                // success — it means the Forge replied and simply wants a login.
                ForgeApi.reachable()
                onReady()
            } catch (e: Exception) {
                Session.host = previous
                problem = (e as? ForgeError)?.friendly
                    ?: e.message
                    ?: "Nothing answered at $url."
            } finally {
                busy = false
            }
        }
    }

    Surface(Modifier.fillMaxSize(), color = MaterialTheme.colorScheme.background) {
        Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
            Column(
                Modifier
                    .widthIn(max = 460.dp)
                    .fillMaxWidth()
                    .verticalScroll(rememberScrollState())
                    .padding(24.dp),
                horizontalAlignment = Alignment.CenterHorizontally,
            ) {
                if (!short) {
                    Image(
                        painter = painterResource(R.drawable.login_mark),
                        contentDescription = null,
                        modifier = Modifier.size(110.dp),
                    )
                }
                Text(
                    "Set up",
                    style = MaterialTheme.typography.headlineMedium,
                    color = MaterialTheme.colorScheme.secondary,
                )
                Spacer(Modifier.height(12.dp))
                Text(
                    "This app is the remote control. The Forge itself runs " +
                        "on your PC, and it must be running before this can do anything.",
                    style = MaterialTheme.typography.bodyMedium,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )

                Spacer(Modifier.height(20.dp))
                OutlinedTextField(
                    value = host,
                    onValueChange = { host = it },
                    label = { Text("Address of that PC") },
                    placeholder = { Text("192.168.1.50") },
                    singleLine = true,
                    enabled = !busy,
                    modifier = Modifier.fillMaxWidth(),
                    keyboardOptions = KeyboardOptions(imeAction = ImeAction.Next),
                )
                Spacer(Modifier.height(10.dp))
                OutlinedTextField(
                    value = port,
                    onValueChange = { port = it.filter { c -> c.isDigit() } },
                    label = { Text("Port") },
                    singleLine = true,
                    enabled = !busy,
                    modifier = Modifier.fillMaxWidth(),
                    keyboardOptions = KeyboardOptions(
                        keyboardType = KeyboardType.Number,
                        imeAction = ImeAction.Go,
                    ),
                )

                Spacer(Modifier.height(16.dp))
                Card(Modifier.fillMaxWidth()) {
                    Column(Modifier.padding(16.dp)) {
                        Text(
                            "Where do I find the address?",
                            style = MaterialTheme.typography.titleSmall,
                            color = MaterialTheme.colorScheme.secondary,
                        )
                        Spacer(Modifier.height(8.dp))
                        Text(
                            "On the PC running the Forge, open a command window and type " +
                                "ipconfig on Windows, or ip addr on Linux. Use the address " +
                                "starting 192.168 or 10.\n\n" +
                                "The port is 7860 unless you changed it.\n\n" +
                                "Away from home? Put both machines on a VPN such as " +
                                "Tailscale and use the address it gives you.",
                            style = MaterialTheme.typography.bodySmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                    }
                }

                problem?.let {
                    Spacer(Modifier.height(16.dp))
                    Card(
                        colors = CardDefaults.cardColors(
                            containerColor = MaterialTheme.colorScheme.error.copy(alpha = 0.15f)
                        ),
                        modifier = Modifier.fillMaxWidth(),
                    ) {
                        Text(
                            it,
                            Modifier.padding(16.dp),
                            color = MaterialTheme.colorScheme.error,
                        )
                    }
                }

                Spacer(Modifier.height(20.dp))
                Button(
                    onClick = { test() },
                    enabled = !busy && host.isNotBlank(),
                    modifier = Modifier.fillMaxWidth().height(52.dp),
                ) {
                    if (busy) {
                        CircularProgressIndicator(
                            Modifier.size(20.dp),
                            strokeWidth = 2.dp,
                            color = MaterialTheme.colorScheme.onPrimary,
                        )
                    } else {
                        Text("Connect")
                    }
                }
                Spacer(Modifier.height(32.dp))
            }
        }
    }
}
