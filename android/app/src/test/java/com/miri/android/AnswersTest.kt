package com.miri.android

import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class AnswersTest {
    @Test fun yes() = assertTrue(Answers.isYes("כן"))
    @Test fun yesSentence() = assertTrue(Answers.isYes("כן, תשלחי"))
    @Test fun yesEnglish() = assertTrue(Answers.isYes("Yes"))
    @Test fun noIsNotYes() = assertFalse(Answers.isYes("לא"))
    @Test fun no() = assertTrue(Answers.isNo("לא תודה"))
    @Test fun lashorIsNotNo() = assertFalse(Answers.isNo("לאשר"))
    @Test fun stop() = assertTrue(Answers.isStop("עצרי"))
    @Test fun stopShort() = assertTrue(Answers.isStop("די, עצרי"))
    @Test fun longSentenceIsNotStop() = assertFalse(Answers.isStop("תפתחי את וואטסאפ ותבטלי את ההתראה של עצרי"))
    @Test fun normalRequestIsNotStop() = assertFalse(Answers.isStop("תפתחי את המצלמה"))
}
