# SimAI

**Your AI. Your Memory. Your Control.**

> **Durum: Faz 0 — mimari ve planlama.** Henüz çalıştırılabilir kod yok.
> Aşağıdaki her şey *planlanan* tasarımı anlatır. "Mevcut özellikler" başlığı
> altında, geçen testlerle birlikte görünene kadar hiçbir özellik tamamlanmış
> ya da destekleniyor kabul edilmemelidir.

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

Henüz yok. Bkz. [ROADMAP.md](ROADMAP.md).

## Planlanan yetenekler (geliştirilmedi)

- Streaming yanıtlı kalıcı sohbet
- Bütçe, checkpoint, çökme sonrası kurtarma ve kullanıcı onayı içeren özgün agent harness
- Kullanıcıya ait hafıza (görüntüleme, arama, düzenleme, silme, dışa aktarma) ve hibrit arama
- Proaktif motor: zamanlanmış görevler, harici olaylar, hedefler, sessiz saatler
- Model gateway: önce Anthropic ve OpenAI uyumlu uç noktalar (Ollama dahil)
- Google Takvim ve Gmail için salt-okunur entegrasyon (MVP), MCP daha sonra
- Faaliyet/denetim kaydı ve maliyet takibi
- Docker Compose ile kurulum: geliştirme için macOS, üretim için Linux VPS

## Güvenlik ve gizlilik yaklaşımı

- Yetkilendirme kararını LLM değil, tool çalıştırma sınırındaki deterministik politika motoru verir. Varsayılan olarak her şey reddedilir.
- Riskli işlemler (e-posta gönderme, takvim değiştirme, silme, paylaşma) parametreye bağlı, tek kullanımlık bir onay gerektirir.
- Zorunlu telemetri yok. Merkezi bir SimAI servisi yok.
- **Self-hosted olmak, verinin tamamen yerelde kaldığı anlamına gelmez.** Bulut bir LLM sağlayıcısı kullanıldığında, o sağlayıcıya gönderilen bağlam sunucunuzdan çıkar.

## Lisans

Henüz seçilmedi. Lisans kararı sahibinin onayını bekliyor. LICENSE dosyası oluşturulana kadar hiçbir lisans verilmiş sayılmaz.
