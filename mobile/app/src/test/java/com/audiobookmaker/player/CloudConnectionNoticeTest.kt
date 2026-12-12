package com.audiobookmaker.player

import org.junit.Assert.*
import org.junit.Test

class CloudConnectionNoticeTest {
    @Test fun `retries and screen recreation share one notice until process restarts`() {
        val process = OncePerProcessNotice()
        assertTrue(process.claim())
        repeat(100) { assertFalse(process.claim()) }
        assertTrue(OncePerProcessNotice().claim())
    }
}
