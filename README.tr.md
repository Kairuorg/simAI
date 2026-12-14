# SimAI

**Your AI. Your Memory. Your Control.**

> **Durum: Faz 6 — MVP-β (pre-alpha).** Yalnızca "Mevcut özellikler"
> başlığındaki işlevler var. Geri kalan her şey *planlanan* tasarımdır.

[English README](README.md)

SimAI; açık kaynaklı, self-hosted ve proaktif çalışan bir kişisel yapay zeka ajan
platformu olarak planlanıyor. Kullanıcı kendi asistanını kendi altyapısında
çalıştırır. Hafızasını görüntüleyip düzenleyebilir, model sağlayıcısını
seçebilir. Her eylem LLM'den bağımsız, deterministik bir politika ve onay
katmanından geçer.

SimAI bağımsız olarak geliştirilmektedir. Herhangi bir yapay zeka şirketiyle
(OpenAI, Anthropic, Google dahil) resmi bir bağlantısı yoktur ve hiçbir ürünün
kopyası değildir.

## Mevcut özellikler

Apple Silicon macOS ve Docker Desktop üzerinde test edildi:

- Tek seferlik kurulum koduyla korunan ilk kurulum ve tek sahip hesabı
- Sunucu tarafı oturumlarla giriş/çıkış; CSRF koruması ve hız sınırı
- Şifreli kimlik bilgisi kasası (yalnızca backend'de; OAuth token'larını saklar)
- Türkçe/İngilizce, açık/koyu temalı web arayüzü: sohbet, asistan ayarları ve etkinlik sayfası
- Anthropic Claude ya da Ollama gibi yerel, OpenAI uyumlu bir sunucu üzerinden akışlı
  (SSE) sohbet; asistana ad verme ve model seçme adımı
- Yeniden deneme, yedek modele geçiş, sağlayıcı başına veri sınıfı sınırı ve maliyet
  kaydı içeren model geçidi
- Kesin bütçe durdurmaları: çalışma başına adım, çalışma başına maliyet, günlük maliyet
- Deterministik politika motoru arkasındaki araçlar: izin verilir, engellenir ya da
  onayın beklenir (onaylar tam olarak o eyleme bağlıdır, tek kullanımlıktır ve süresi dolar)
- Küçük bir not aracı seti (oluştur, listele, sil; silme onay ister)
- Sahibi olduğun hafıza: asistan önerir, sen onaylarsın; arama (kelime + yerel anlamsal
  embedding), geçmişiyle düzenleme, silme (vektörler dahil), JSON/Markdown dışa aktarma,
  "bunu hatırlama" kuralları, çelişki incelemesi; onaylı hafızalar sohbette her modelin
  veri sınıfı sınırı içinde kullanılır
- Otomasyonlar: asistanı çalıştıran (ya da yalnızca hatırlatan) günlük veya hafta içi
  zamanlanmış görevler; otonomi seviyeleri, bekleme süreleri, günlük sınırlar ve bütçe;
  sonuçlar sessiz saatlere uyarak uygulama içi bildirim olarak gelir
- Son tarihli ve hatırlatmalı hedefler
- Kendi OAuth istemcinle salt okunur Google Takvim: bağlama, sağlık denetimi, erişim
  dolunca yeniden bağlanma, bağlantıyı kesme (Google'da da geri alınır)
- Günlük özet otomasyonu: bugünün takvimi ve yaklaşan hedefler; gerçek verilere karşı
  denetlenen kısa bir özet (uydurma toplantı ya da saat yok); Bugün sayfasında ve
  bildirim olarak
- Salt okunur Gmail (aynı Google bağlantısı, izin yetenek bazında seçilir) ve teklif
  takibi akışı: yanıtsız gönderilmiş teklifler → senin incelemen → orijinal metne karşı
  denetlenen (yeni fiyat, tarih, link ya da adres eklenemez) ve SimAI'de kalan taslaklar;
  maili sen gönderirsin
- Küçük bir workflow motoru (koşullu ve onay adımlı, kodla tanımlı adımlar)
- Tarayıcı başına Web Push bildirimleri (yalnızca başlık ve bağlantı; sessiz saatlere uyar)
- Başlık uyarılı RSS/Atom kaynakları; dış isteklerde SSRF koruması
- Streamable HTTP üzerinden uzak MCP araçları: her aracı sen inceleyip açarsın; sunucu
  aracı değiştirirse yeniden kapanır
- Üçüncü taraf içerik (mail, kaynaklar, MCP çıktısı) veri olarak işlenir: bunu okuyan
  çalışmalar hassas ya da uzak eylemlerden önce onay ister
- Çökmeye dayanıklı arka plan çalışmaları: ayrı bir worker süreci; çöken bir çalışma
  araç çağrılarını tekrarlamadan kaldığı yerden devam eder
- Her model ve araç çağrısı için yalnızca eklemeli, hash zincirli ve doğrulanabilir denetim kaydı
- Docker Compose geliştirme ortamı, CI yapılandırması ve güvenlik kontrolleri

Entegrasyonlar: Google Takvim ve Gmail (salt okunur), RSS kaynakları, uzak MCP
sunucuları; bkz. [docs/integrations/](docs/integrations/) ve [ROADMAP.md](ROADMAP.md).

## Hızlı başlangıç (yalnızca yerel geliştirme)

```bash
./scripts/dev-init.sh
docker compose --env-file .env -f deploy/compose.yaml -f deploy/compose.dev.yaml up -d --build --wait
```

Ardından http://localhost:8080 adresini aç ve `api` loglarında yazan kurulum kodunu gir.

## Planlanan yetenekler (geliştirilmedi)

- Gelen webhook'lar; MCP OAuth ve sandbox içinde stdio MCP sunucuları
- Masaüstü ve mobil Companion uygulamaları
- Docker Compose ile kurulum: geliştirme için macOS, üretim için Linux VPS

## Güvenlik ve gizlilik yaklaşımı

- Yetkilendirme kararını LLM değil, tool çalıştırma sınırındaki deterministik politika motoru verir. Varsayılan olarak her şey reddedilir.
- Riskli işlemler (e-posta gönderme, takvim değiştirme, silme, paylaşma) parametreye bağlı, tek kullanımlık bir onay gerektirir.
- Zorunlu telemetri yok. Merkezi bir SimAI servisi yok.
- **Self-hosted olmak, verinin tamamen yerelde kaldığı anlamına gelmez.** Bulut bir LLM sağlayıcısı kullanıldığında, o sağlayıcıya gönderilen bağlam sunucunuzdan çıkar.

## Lisans

Henüz seçilmedi. Lisans kararı sahibinin onayını bekliyor. LICENSE dosyası oluşturulana kadar hiçbir lisans verilmiş sayılmaz.
