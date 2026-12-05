package org.theforge.app

import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.DpSize
import androidx.compose.ui.unit.dp
// The Coil loader lives on ForgeApplication — that is the only place Coil
// looks for it.
class MainActivity : ComponentActivity() {

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        Session.init(this)

        setContent {
            ForgeTheme {
                var needsSetup by remember { mutableStateOf(Session.needsSetup) }
                var signedIn by remember { mutableStateOf(Session.isLoggedIn) }
                var offline by remember { mutableStateOf(false) }
                // Bumped by Retry. Flipping signedIn off and on would not work —
                // it ends on the same value, so the effect below never re-runs.
                var recheck by remember { mutableIntStateOf(0) }
                // Which tabs this account may use. Remembered from last time, so the right screens show at once,
                // even with no connection; refreshed from the Forge whenever it can be reached.
                var screens by remember { mutableStateOf(visibleScreens(Session.tabs)) }

                // A stored cookie can go stale, so it is checked once at start.
                // Only the Forge actually REFUSING it signs you out. If the Forge
                // simply cannot be reached — Tailscale off, PC asleep — the login
                // is kept and the screens show their own plain-English errors.
                LaunchedEffect(signedIn, recheck) {
                    if (signedIn) {
                        when (ForgeApi.checkAuth()) {
                            AuthState.OK -> {
                                offline = false
                                runCatching { ForgeApi.refreshAccount() }.onSuccess {
                                    screens = visibleScreens(Session.tabs)
                                }
                            }
                            AuthState.UNREACHABLE -> offline = true
                            AuthState.REJECTED -> {
                                Session.logOut()
                                signedIn = false
                            }
                        }
                    }
                }

                Surface(
                    Modifier.fillMaxSize(),
                    color = MaterialTheme.colorScheme.background,
                ) {
                    when {
                        needsSetup -> SetupScreen(onReady = { needsSetup = false })
                        signedIn -> ForgeApp(
                            screens = screens,
                            offline = offline,
                            onRetry = { recheck++ },
                            onSignedOut = { signedIn = false },
                        )
                        else -> LoginScreen(onSignedIn = { signedIn = true })
                    }
                }
            }
        }
    }
}

@Composable
private fun ForgeApp(
    screens: List<Screen>,
    offline: Boolean,
    onRetry: () -> Unit,
    onSignedOut: () -> Unit,
) {
    // Which screen is showing survives rotation, because rememberSaveable
    // outlives the configuration change.
    var current by rememberSaveable { mutableStateOf(Screen.GALLERY) }
    // An account that loses a tab (or a stale remembered screen) falls back to the first one it may use.
    if (current !in screens) current = screens.firstOrNull() ?: Screen.VAULT

    // Measure the real window rather than asking the device what it is. This is
    // what makes portrait and landscape the same code path.
    BoxWithConstraints(Modifier.fillMaxSize()) {
        val size = DpSize(maxWidth, maxHeight)
        ForgeScaffold(size = size, current = current, screens = screens, onSelect = { current = it }) { inner ->
            Column(inner.fillMaxSize()) {
                if (offline) OfflineBanner(onRetry)
                when (current) {
                    Screen.QUICK -> QuickConjureScreen(Modifier.weight(1f))
                    Screen.GALLERY -> GalleryScreen(Modifier.weight(1f), onNavigate = { current = it })
                    Screen.LAB -> MonsterLabScreen(Modifier.weight(1f))
                    Screen.LTX -> LtxAnimScreen(Modifier.weight(1f), onNavigate = { current = it })
                    Screen.QUEUE -> QueueScreen(Modifier.weight(1f))
                    Screen.MOUNTAIN -> MountainScreen(Modifier.weight(1f))
                    Screen.T2V -> TextToVideoScreen(Modifier.weight(1f), onNavigate = { current = it })
                    Screen.VAULT -> VaultScreen(onSignedOut = onSignedOut, modifier = Modifier.weight(1f))
                    Screen.STORYBOARD -> StoryboardScreen(Modifier.weight(1f))
                    Screen.IMG2IMG -> Img2ImgScreen(Modifier.weight(1f))
                    Screen.SHARED -> SharedScreen(Modifier.weight(1f))
                    Screen.JAIL -> JailScreen(Modifier.weight(1f))
                    Screen.VISION -> VisionScreen(Modifier.weight(1f), onNavigate = { current = it })
                    Screen.REPAIR -> RepairScreen(Modifier.weight(1f))
                }
            }
        }
    }
    MissingOfferHost()
}

/**
 * Shown when the Forge could not be reached at start-up. The login is kept —
 * this is a "cannot reach it" notice, not a sign-out.
 */
@Composable
private fun OfflineBanner(onRetry: () -> Unit) {
    Surface(
        color = MaterialTheme.colorScheme.error.copy(alpha = 0.18f),
        modifier = Modifier.fillMaxWidth(),
    ) {
        Row(
            Modifier.padding(horizontal = 16.dp, vertical = 10.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Text(
                "Cannot reach ${Session.host}. Is Tailscale on?",
                color = MaterialTheme.colorScheme.error,
                style = MaterialTheme.typography.bodySmall,
                modifier = Modifier.weight(1f),
            )
            TextButton(onClick = onRetry) { Text("Retry") }
        }
    }
}
