# Xavira prompt ipuçları: bize uygulanabilir olanlar

Kaynak: Xavira dokümanı (prompt tips, giyim, çerçeveleme, hata kodları). 2026-12-02 tarihinde
mevcut koda karşı okundu. Hiçbir madde henüz koda uygulanmadı; "Öneri" olanlar onay bekler.
Modelimiz `realistic-v2` (yaklaşık 22 sn, yüzü en iyi koruyan model), çıktı `clothed_pose: true`.

## 1. Zaten doğru yaptıklarımız

- İngilizce, kısa, düz cümle ("taking a selfie, in a cafe, wearing white t-shirt and blue jeans, ...").
- Yüzü/saçı/yaşı tarif etmiyoruz (kimlik avatardan geliyor).
- Prompt içinde olumsuzluk yok ("no", "not" yok).
- Kıyafeti her seferinde prompt'a yazıyoruz (referans kıyafeti taşımıyor).
- Üst ve alt giyim adlandırılıyor (dış katman tek başına bırakılmıyor).
- 202 + `poll_url` ile bekleme, 422 `output_blocked` ve `moderation_blocked` için reddedildi + kredi iadesi.
- `Idempotency-Key` gönderiyoruz (şimdilik her çağrıda rastgele, bkz. 2.7).
- Karakterlerin yaşı 18+ (Xavira'nın yaş denetimi cinsel bağlamda genç görünenleri durdurur).

## 2. Öneriler (bize uygulanabilir)

1. **`/photo` ile çıplak istek giyinik dönebilir (büyük ihtimalle hata).**
   Dokümana göre prompt'ta kıyafet adı ve çıplaklık kelimesi yoksa Xavira kendisi sıradan bir
   kıyafet ekler (2026-09-15'ten beri). Bizim "unclothed" sahne yolu (`/photo` ve sohbetten türeyen
   sahne) kıyafeti boş bırakıyor ve prompt'a `nude`/`topless` yazmıyor, yani istek giyinik dönebilir
   ve kredi düşer. `/art` yolunda kullanıcının metni zaten geçtiği için etkilenmez.
   Öneri: unclothed sahnede prompt'a açıkça `nude` yazmak. Canlıda doğrulanmalı (kod yazmadan test edilemez).
   Not: serbest metinle çıplaklık güvenilir değil (6 denemede 2). Dokümanın önerisi kütüphane pozu (`pose`).
2. **Çerçeve kelimeleri `realistic-v2`'de yok sayılır.** "posing for a close-up portrait" metni işe yaramaz;
   bunun yerine `"framing": "close_up"` (yalnız realistic-v2 ve semireal-v1; diğer modelde 400
   `invalid_framing`) ya da `"full_body"` gönderilmeli. `XAVIRA_MODEL` ayarına bağlı olmalı.
   Çerçeveyi prompt'un başına koymak da işe yarıyor, ama prompt kısa kalmalı.
3. **Yüz tanınırlığı için yakın plan.** Geniş çekimde yüz küçük kalır ve benzerlik düşer. Varsayılan
   pozları yakın/orta plana kaydırmak (selfie, portrait, sitting) ve `full_body`yi nadir kullanmak
   kimliği korur. Geniş çekim gerekirse aynı sahnenin yakın planını da almak. Vücut parçası
   hataları (kol kayması gibi) tam boy çekimlerde daha sık olur.
4. **Serbest metindeki poz kelimeleri kütüphane pozuna eşleşir.** "sitting", "standing", "walking", "lying down"
   metinde geçince Xavira bir şablon seçer. Tarafsız duruşlar artık giyinik şablonlara gider (sorun değil),
   ama emin olmak için yanıttaki `matched_pose` loglanmalı. İstemediğimiz eşleşme olursa `pose: "none"`.
5. **`/photo` için `withheld` (reddedilen) görüntü oranı ~%5.** Giyinik (`clothed_pose`) her görüntü çıplaklık
   denetiminden geçer; temiz görüntülerin yaklaşık 1/20'si de durdurulur (ıslak mayo, ince beyaz üst).
   Durdurulan görüntü için Xavira ücret almaz, biz de krediyi iade ediyoruz, ama kullanıcı "yapamadım" mesajı görüyor.
   Öneri: bir kez otomatik tekrar (farklı kıyafet ve aynı sahne). Ücretsiz olduğu için maliyet artmaz.
   Aynı tohumla tekrar etmeyin: aynı kare çıkar. `OUTFITS` içinde riskli olanları gözden geçirin:
   beyaz ince üst ("white t-shirt", "white linen shirt") ve plaj/havuzda "swimsuit".
6. **Açık önlü giysi riski.** "navy blazer", "denim jacket", "cardigan" açık ön demek; model açabilir
   (blazer ve ceket en zor durum, aynı sahnede seed değiştirmek çözmez, sözcük değişmeli). Kapalı bir üst
   katmanla verilen sürümlere geçmek ya da listeden çıkarmak güvenli. "zipped hoodie", "buttoned shirt"
   gibi bağlantı sözcükleri kullanmayın.
7. **`Idempotency-Key` şu an her çağrıda rastgele.** Yeniden deneme eklersek (bkz. 5) ağ kopmasında çift ücret
   riskini önlemek için anahtar bizim `image_generations` satır kimliğinden türetilmeli (aynı deneme = aynı anahtar).
8. **Hata kodlarını ayrı ele alma.** `503 moderation_unavailable` (güvenle tekrar denenebilir) ve `429 rate_limited`
   (`Retry-After` < 60 sn) şu an genel "başarısız" olarak işleniyor. Birer kez tekrar deneyip sonra iade etmek daha iyi.
   `402` Xavira bakiyesi bitti (zaten ERROR logu var).
9. **Prompt sonundaki "natural light, candid photo".** Xavira ışığı ve görünümü kendisi ekliyor ("kalite/stil
   kelimesi gerek yok"). Zararsız, ama kaldırmak prompt'u kısaltır (kısa prompt çerçeveyi daha iyi uygular).
   Düşük öncelik.
10. **Çeşitlilik koddan gelmeli, prompt'tan değil.** "vary the setting" gibi yönergeler çizilir, uygulanmaz.
    Biz zaten yer ve pozu kodda seçiyoruz (`parse_scene`); tohum (`seed`) ise gönderilmiyor. Tohum her istekte
    farklı olmalı; belgede açık yazmıyor, varsayılanın rastgele olduğu canlıda doğrulanmalı.
11. **`/art` metni Türkçe gidiyor.** Xavira İngilizce dışı Latin yazılı metinleri artık çeviriyor
    (`translated_prompt` uyarısı döner). Çalışır, ama `translated_prompt`u loglamak yanlış çeviriyi yakalar.
12. **Webhook** (HMAC imzalı) yerine şimdilik `poll` kalsın. Bot long-polling çalışıyor, dışarıdan erişilebilir
    uç yok. Web API'si gelince webhook mantıklı olur.

## 3. Karakter/YAML tarafı (ChatGPT/Tolga)

- `appearance` alanı: dövme, yara izi, çil, piercing gibi her görüntüde gelmesi gereken kalıcı ayrıntılar buraya.
- Avatar net, önden bir yüz olmalı: benzerlik avatardan geliyor, prompt'ta yüzü tekrar tarif etmeyin.
- `scene` alanı yalnızca bir kerelik temel avatarı etkiler (ışık, ruh hali, mekân).
- Yüz maskesi/gözlük gibi eşyalar renk yazmadan, yerle tarif edilmeli ("domino mask over eyes").
- `semireal-v1` yüzleri daha genç çizer ve yaş denetimine takılabilir; `realistic-v2` kalsın.
- Model ve poz kütüphaneleri model bazlı; bir pozun karakterin modelinde ve cinsiyetinde şablonu yoksa 400 `pose_not_supported`.

## 4. Bizi ilgilendirmeyenler

Video (`video-v1`), anime modelleri (etiket tarzı prompt), MCP sunucusu, `censor` seçeneği (mozaik/bulanıklaştırma),
`raw_prompt`, `clothed_confidence` (`clothed_pose` zaten çıkışı denetliyor).

## 5. Önerilen sıra

1. (2.1) çıplak istek için prompt kontrolü, canlıda deneyerek.
2. (2.5, 2.8) reddedilen/503/429 için bir otomatik tekrar + iade.
3. (2.2, 2.3, 2.4) `framing` ve `matched_pose` logu.
4. Kalanlar düşük öncelik.
