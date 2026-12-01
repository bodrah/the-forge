package org.theforge.app

import androidx.compose.foundation.Image
import androidx.compose.foundation.layout.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.launch

/**
 * Transmute: hand the prompt to the LLM on the Forge and get a richer one back.
 *
 * Every screen that sends a prompt gets this same row, so the button behaves
 * identically everywhere. The rewrite replaces the text in place and keeps the
 * original for one undo — the LLM sometimes wanders off, and losing what you
 * typed to a button press is not acceptable.
 *
 * `kind` picks the flavour the server writes for: "image" or "video".
 */
@Composable
fun TransmuteRow(
    text: String,
    kind: String,
    enabled: Boolean = true,
    modifier: Modifier = Modifier,
    /**
     * Pictures to look at. When this is non-empty the rewrite goes through the
     * vision model instead of the plain text one — it reads the actual image and
     * bends what you typed to fit what is in it. Used by LTX Anim.
     */
    visionPaths: List<String> = emptyList(),
    onResult: (String) -> Unit,
) {
    var busy by remember { mutableStateOf(false) }
    var previous by remember { mutableStateOf<String?>(null) }
    var note by remember { mutableStateOf<String?>(null) }
    var failed by remember { mutableStateOf(false) }
    var progress by remember { mutableStateOf("") }
    val scope = rememberCoroutineScope()
    val usesVision = visionPaths.isNotEmpty()

    Row(
        modifier.fillMaxWidth(),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        TextButton(
            onClick = {
                val original = text
                busy = true; note = null; failed = false; progress = ""
                scope.launch {
                    try {
                        val out = if (usesVision) {
                            ForgeApi.visionMotionPrompt(
                                paths = visionPaths,
                                guidance = original.trim(),
                                onWaiting = { progress = it },
                            )
                        } else {
                            ForgeApi.transmute(original.trim(), kind)
                        }
                        if (out.isBlank()) {
                            note = "It came back empty. Prompt left alone."
                            failed = true
                        } else {
                            previous = original
                            onResult(out)
                            note = "Transmuted."
                        }
                    } catch (e: Exception) {
                        note = (e as? ForgeError)?.friendly ?: e.message ?: "Transmute failed."
                        failed = true
                    } finally {
                        busy = false
                        progress = ""
                    }
                }
            },
            // Vision needs a picture, not words — it can run with an empty box
            // and describe what it sees. The text rewriter needs something to
            // rewrite.
            enabled = enabled && !busy && (usesVision || text.isNotBlank()),
        ) {
            if (busy) {
                CircularProgressIndicator(Modifier.size(16.dp), strokeWidth = 2.dp)
            } else {
                // The same sigil the desktop uses on its Transmute button.
                Image(
                    painter = painterResource(R.drawable.ic_transmute),
                    contentDescription = null,
                    modifier = Modifier.size(20.dp),
                )
            }
            Spacer(Modifier.width(8.dp))
            Text(
                when {
                    busy && progress.isNotBlank() -> progress
                    busy -> "Transmuting…"
                    usesVision -> "Transmute (vision)"
                    else -> "Transmute"
                }
            )
        }

        previous?.let { old ->
            TextButton(
                onClick = { onResult(old); previous = null; note = "Put back." },
                enabled = !busy,
            ) { Text("⟲ Undo") }
        }

        Spacer(Modifier.weight(1f))

        note?.let {
            Text(
                it,
                style = MaterialTheme.typography.labelSmall,
                color = if (failed) MaterialTheme.colorScheme.error
                        else MaterialTheme.colorScheme.secondary,
            )
        }
    }
}
