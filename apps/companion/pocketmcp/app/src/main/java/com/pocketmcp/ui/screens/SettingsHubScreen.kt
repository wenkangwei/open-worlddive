package com.pocketmcp.ui.screens

import androidx.compose.foundation.ExperimentalFoundationApi
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.pager.HorizontalPager
import androidx.compose.foundation.pager.rememberPagerState
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.runtime.snapshotFlow
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import com.pocketmcp.ui.components.SegmentedControl
import kotlinx.coroutines.launch

/**
 * Settings hub: Server / Tools / Preferences / Diagnostics.
 * Bottom nav owns the Settings entry; top tabs support tap and horizontal swipe.
 */
@OptIn(ExperimentalFoundationApi::class)
@Composable
fun SettingsHubScreen(
    serverContent: @Composable () -> Unit,
    toolsContent: @Composable () -> Unit,
    preferencesContent: @Composable () -> Unit,
    diagnosticsContent: @Composable () -> Unit,
    modifier: Modifier = Modifier
) {
    val labels = listOf("Server", "Tools", "Preferences", "Diagnostics")
    val pagerState = rememberPagerState(pageCount = { labels.size })
    val scope = rememberCoroutineScope()
    var tab by remember { mutableStateOf(0) }

    LaunchedEffect(pagerState) {
        snapshotFlow { pagerState.currentPage }.collect { page -> tab = page }
    }

    Column(modifier = modifier.fillMaxSize()) {
        Text(
            text = "Settings",
            style = MaterialTheme.typography.headlineSmall,
            fontWeight = FontWeight.Bold,
            modifier = Modifier.padding(start = 16.dp, end = 16.dp, top = 12.dp, bottom = 2.dp)
        )
        SegmentedControl(
            labels = labels,
            selectedIndex = tab,
            onSelect = { index ->
                tab = index
                scope.launch { pagerState.animateScrollToPage(index) }
            },
            modifier = Modifier
                .fillMaxWidth()
                .padding(horizontal = 16.dp)
                .padding(bottom = 6.dp)
        )
        HorizontalPager(
            state = pagerState,
            modifier = Modifier
                .weight(1f)
                .fillMaxWidth()
        ) { page ->
            when (page) {
                0 -> serverContent()
                1 -> toolsContent()
                2 -> preferencesContent()
                else -> diagnosticsContent()
            }
        }
    }
}
