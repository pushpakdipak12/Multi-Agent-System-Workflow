"""Which language the patient writes in, and the fixed messages the assistant sends itself."""
import re

MARATHI_HINTS = ["आहे", "आहेत", "हवी", "हवा", "पाहिजे", "मला", "माझी", "माझा", "माझ्या", "उद्या", "का?", "कधी",
                 "रद्द करा", "तपास", "किती", "लागतात", "उघडे", "असते", "सकाळी", "संध्याकाळी", "भेटतील"]
MR_LATIN = ["aahe", "ahe", "pahije", "hawi", "havi", "udya", "majha", "maza", "majhi", "mala", "kara", "chalel",
            "sandhyakali", "sakali", "aahet", "kay ", " cha ", "sathi", "yaycha", "tumchya"]
HI_LATIN = ["hai", "kal ", "mujhe", "mera", "meri", "karwana", "karwani", "kitna", "kitne", "kya", "baje", "shaam",
            "subah", "milega", "milna", "kar do", "haan", "nahi", "ke liye", "lagau", "kaunsi"]


def detect_language(text: str) -> str:
    """-> en, hi, mr, hinglish or mr-en."""
    if re.search(r"[\u0900-\u097F]", text):
        return "mr" if any(h in text for h in MARATHI_HINTS) else "hi"
    t = f" {text.lower()} "
    mr = sum(h in t for h in MR_LATIN)
    hi = sum(h in t for h in HI_LATIN)
    if mr and mr >= hi:
        return "mr-en"
    if hi:
        return "hinglish"
    return "en"


TEMPLATES = {
    "greeting": {
        "en": "Hello! I'm the clinic's booking assistant (an AI). I can book, move or cancel an appointment, or answer questions about our services, fees and timings. How can I help?",
        "hi": "नमस्ते! मैं क्लिनिक का बुकिंग असिस्टेंट (AI) हूँ। मैं अपॉइंटमेंट बुक करने, बदलने या रद्द करने, और फीस या समय के सवालों में मदद कर सकता हूँ।",
        "mr": "नमस्कार! मी क्लिनिकचा बुकिंग असिस्टंट (AI) आहे. अपॉइंटमेंट बुक करणे, बदलणे किंवा रद्द करणे, आणि फी किंवा वेळेबद्दल माहिती देऊ शकतो.",
    },
    "thanks": {"en": "You're welcome! Message here any time.", "hi": "धन्यवाद! कभी भी यहाँ मैसेज करें।",
               "mr": "धन्यवाद! कधीही इथे मेसेज करा."},
    "refuse": {"en": "Sorry, I can't help with that. I can help you book, move or cancel your own appointment, or answer questions about the clinic.",
               "hi": "माफ़ कीजिए, मैं इसमें मदद नहीं कर सकता। मैं आपकी अपनी अपॉइंटमेंट में मदद कर सकता हूँ।",
               "mr": "माफ करा, यात मी मदत करू शकत नाही. तुमच्या स्वतःच्या अपॉइंटमेंटसाठी मदत करू शकतो."},
    "clarify": {"en": "Sorry, I didn't follow. Would you like to book an appointment, change or cancel one, or ask about fees and timings?",
                "hi": "माफ़ कीजिए, समझ नहीं आया। क्या आप अपॉइंटमेंट बुक करना, बदलना या रद्द करना चाहते हैं, या फीस/समय के बारे में पूछना चाहते हैं?",
                "mr": "माफ करा, समजले नाही. तुम्हाला अपॉइंटमेंट बुक करायची, बदलायची किंवा रद्द करायची आहे, की फी/वेळेबद्दल विचारायचे आहे?"},
    "handoff_medical": {
        "en": "I'm the clinic's booking assistant, so I can't give medical advice. I've passed your message to the clinic team, and they will reply here. If it is severe or an emergency, please call the clinic now or dial 108. I can also book the earliest consultation for you once they reply.",
        "hi": "मैं क्लिनिक का बुकिंग असिस्टेंट हूँ, इसलिए मेडिकल सलाह नहीं दे सकता। आपका मैसेज क्लिनिक टीम को भेज दिया है, वे यहीं जवाब देंगे। अगर तकलीफ़ ज़्यादा है या इमरजेंसी है, तो अभी क्लिनिक को कॉल करें या 108 डायल करें।",
        "mr": "मी क्लिनिकचा बुकिंग असिस्टंट आहे, त्यामुळे वैद्यकीय सल्ला देऊ शकत नाही. तुमचा मेसेज क्लिनिक टीमला पाठवला आहे, ते इथेच उत्तर देतील. त्रास जास्त असेल किंवा इमर्जन्सी असेल तर आत्ताच क्लिनिकला फोन करा किंवा 108 डायल करा.",
    },
    "pref_saved": {
        "en": "Noted. I'll keep that in mind when I suggest times here. Say \"forget my preferences\" any time to clear it.",
        "hi": "ठीक है, समय सुझाते वक़्त मैं इसका ध्यान रखूँगा। हटाना हो तो \"मेरी पसंद भूल जाओ\" लिखें।",
        "mr": "ठीक आहे, वेळ सुचवताना मी हे लक्षात ठेवेन. काढायचे असल्यास \"माझी आवड विसरून जा\" लिहा.",
    },
    "pref_after_booking": {
        "en": "I can remember that once you've booked your first visit here. Would you like to book one now?",
        "hi": "आपकी पहली अपॉइंटमेंट बुक होने के बाद मैं यह याद रख सकूँगा। क्या अभी बुक करें?",
        "mr": "तुमची पहिली भेट बुक झाल्यावर मी हे लक्षात ठेवू शकेन. आत्ता बुक करूया का?",
    },
    "forgot": {
        "en": "Done. I've cleared your saved doctor and time preferences, and I won't guess them from past visits.",
        "hi": "हो गया। आपकी डॉक्टर और समय की पसंद हटा दी है, और पुरानी विज़िट से अंदाज़ा नहीं लगाऊँगा।",
        "mr": "झाले. तुमची डॉक्टर आणि वेळेची आवड काढून टाकली आहे, आणि जुन्या भेटींवरून अंदाज लावणार नाही.",
    },
    "nothing_saved": {
        "en": "I don't have any preferences saved for you here.",
        "hi": "यहाँ आपकी कोई पसंद सेव नहीं है।",
        "mr": "इथे तुमची कोणतीही आवड सेव्ह केलेली नाही.",
    },
    "handoff_urgent": {
        "en": "This may be urgent. Please call the clinic now, or dial 108 for an ambulance. I've also alerted the clinic team here.",
        "hi": "यह इमरजेंसी हो सकती है। कृपया अभी क्लिनिक को कॉल करें या एम्बुलेंस के लिए 108 डायल करें। क्लिनिक टीम को भी बता दिया है।",
        "mr": "ही इमर्जन्सी असू शकते. कृपया आत्ताच क्लिनिकला फोन करा किंवा ॲम्ब्युलन्ससाठी 108 डायल करा. क्लिनिक टीमलाही कळवले आहे.",
    },
    "handoff_complaint": {
        "en": "I'm sorry about this. I've passed your message to the clinic team, and someone will reply to you here.",
        "hi": "इसके लिए माफ़ी चाहते हैं। आपका मैसेज क्लिनिक टीम को भेज दिया है, कोई यहीं जवाब देगा।",
        "mr": "याबद्दल माफी मागतो. तुमचा मेसेज क्लिनिक टीमला पाठवला आहे, कोणीतरी इथेच उत्तर देईल.",
    },
    "handoff_person": {"en": "Sure. I've asked the clinic team to reply to you here as soon as they can.",
                       "hi": "ज़रूर। क्लिनिक टीम को आपको यहीं जवाब देने के लिए कह दिया है।",
                       "mr": "नक्की. क्लिनिक टीमला तुम्हाला इथेच उत्तर देण्यास सांगितले आहे."},
    "handoff_unclear": {"en": "I'm not sure I can help with this, so I've asked the clinic team to reply to you here.",
                        "hi": "मुझे पक्का नहीं कि मैं इसमें मदद कर पाऊँगा, इसलिए क्लिनिक टीम को कह दिया है।",
                        "mr": "यात मी मदत करू शकेन याची खात्री नाही, म्हणून क्लिनिक टीमला सांगितले आहे."},
    "kept": {"en": "Okay, I've kept your appointment as it is.", "hi": "ठीक है, आपकी अपॉइंटमेंट वैसे ही रखी है।",
             "mr": "ठीक आहे, तुमची अपॉइंटमेंट तशीच ठेवली आहे."},
    "paused": {"en": "Your message is with the clinic team. They'll reply here soon.",
               "hi": "आपका मैसेज क्लिनिक टीम के पास है। वे जल्द ही यहाँ जवाब देंगे।",
               "mr": "तुमचा मेसेज क्लिनिक टीमकडे आहे. ते लवकरच इथे उत्तर देतील."},
    "not_in_docs": {"en": "I don't have that in the clinic's information. Would you like me to ask the clinic team?",
                    "hi": "यह जानकारी क्लिनिक की जानकारी में नहीं है। क्या मैं क्लिनिक टीम से पूछूँ?",
                    "mr": "ही माहिती क्लिनिकच्या माहितीत नाही. मी क्लिनिक टीमला विचारू का?"},
    "back_to_booking": {"en": "Shall we carry on with your booking? Pick a time from the list above.",
                        "hi": "क्या बुकिंग जारी रखें? ऊपर की लिस्ट से समय चुनें।",
                        "mr": "बुकिंग पुढे करूया का? वरच्या यादीतून वेळ निवडा."},
    "back_to_confirm": {"en": "Your held time is still waiting. Reply yes to confirm it.",
                        "hi": "आपका रोका हुआ समय अभी भी है। कन्फ़र्म करने के लिए हाँ लिखें।",
                        "mr": "तुमची राखून ठेवलेली वेळ अजून आहे. कन्फर्म करण्यासाठी हो लिहा."},
}


def say(key: str, lang: str | None) -> str:
    """Fixed messages in Devanagari for Hindi and Marathi; English for English and mixes."""
    options = TEMPLATES[key]
    return options.get(lang or "en") or options["en"]
