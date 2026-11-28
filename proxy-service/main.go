// Jarvis Proxy — deployed on Render.
//
// Purpose: the browser and the Next.js server never contact your home AWS
// EC2 box directly. Everything routes through this small Go service, which
// holds the real EC2 address as a private environment variable. If your home
// IP or EC2 hostname ever changes, you only update it here.
package main

import (
	"bytes"
	"crypto/subtle"
	"encoding/json"
	"io"
	"log"
	"net/http"
	"os"
	"strconv"
	"strings"
	"time"

	"github.com/gin-gonic/gin"
)

func main() {
	awsBrainURL := os.Getenv("AWS_BRAIN_URL")       // e.g. http://<ec2-public-dns>:8000
	gatewaySecret := os.Getenv("GATEWAY_SHARED_SECRET") // must match the Next.js env value
	brainSecret := os.Getenv("BRAIN_SHARED_SECRET")     // separate secret for talking to AWS

	if awsBrainURL == "" || gatewaySecret == "" || brainSecret == "" {
		log.Fatal("AWS_BRAIN_URL, GATEWAY_SHARED_SECRET, and BRAIN_SHARED_SECRET must all be set")
	}

	// The brain address must be https:// — otherwise your secret and your
	// voice recordings cross the internet unencrypted. Set
	// ALLOW_INSECURE_BRAIN=true only for a throwaway local test.
	if !strings.HasPrefix(awsBrainURL, "https://") && os.Getenv("ALLOW_INSECURE_BRAIN") != "true" {
		log.Fatal("AWS_BRAIN_URL must start with https:// (set ALLOW_INSECURE_BRAIN=true to override for local testing)")
	}

	// The brain can take a while (several AI calls + voice synthesis), so the
	// old fixed 15 s was cutting replies off. Configurable; default 45 s.
	timeoutSeconds := 45
	if v, err := strconv.Atoi(os.Getenv("BRAIN_TIMEOUT_SECONDS")); err == nil && v > 0 {
		timeoutSeconds = v
	}

	r := gin.Default()

	r.POST("/relay", func(c *gin.Context) {
		if subtle.ConstantTimeCompare([]byte(c.GetHeader("X-Gateway-Secret")), []byte(gatewaySecret)) != 1 {
			c.JSON(http.StatusUnauthorized, gin.H{"reply": "unauthorized"})
			return
		}

		// Cap the request size (a few seconds of voice is far below this).
		c.Request.Body = http.MaxBytesReader(c.Writer, c.Request.Body, 8<<20)

		var payload map[string]interface{}
		if err := c.ShouldBindJSON(&payload); err != nil {
			c.JSON(http.StatusBadRequest, gin.H{"reply": "bad request"})
			return
		}

		body, _ := json.Marshal(payload)
		client := &http.Client{Timeout: time.Duration(timeoutSeconds) * time.Second}
		req, err := http.NewRequest("POST", awsBrainURL+"/command", bytes.NewReader(body))
		if err != nil {
			c.JSON(http.StatusBadGateway, gin.H{"reply": "could not reach brain server"})
			return
		}
		req.Header.Set("Content-Type", "application/json")
		req.Header.Set("X-Brain-Secret", brainSecret)

		resp, err := client.Do(req)
		if err != nil {
			c.JSON(http.StatusBadGateway, gin.H{"reply": "brain server unreachable"})
			return
		}
		defer resp.Body.Close()

		respBody, _ := io.ReadAll(resp.Body)
		c.Data(resp.StatusCode, "application/json", respBody)
	})

	// The website tells us the hidden terminal was opened (the secret phrase was
	// typed). Forwarded to the brain, which logs it and can alert you.
	r.POST("/event", func(c *gin.Context) {
		if subtle.ConstantTimeCompare([]byte(c.GetHeader("X-Gateway-Secret")), []byte(gatewaySecret)) != 1 {
			c.JSON(http.StatusUnauthorized, gin.H{"reply": "unauthorized"})
			return
		}
		c.Request.Body = http.MaxBytesReader(c.Writer, c.Request.Body, 64<<10)
		var payload map[string]interface{}
		if err := c.ShouldBindJSON(&payload); err != nil {
			c.JSON(http.StatusBadRequest, gin.H{"reply": "bad request"})
			return
		}
		body, _ := json.Marshal(payload)
		client := &http.Client{Timeout: 10 * time.Second}
		req, err := http.NewRequest("POST", awsBrainURL+"/portal_event", bytes.NewReader(body))
		if err != nil {
			c.JSON(http.StatusBadGateway, gin.H{"reply": "could not reach brain server"})
			return
		}
		req.Header.Set("Content-Type", "application/json")
		req.Header.Set("X-Brain-Secret", brainSecret)
		resp, err := client.Do(req)
		if err != nil {
			c.JSON(http.StatusBadGateway, gin.H{"reply": "brain server unreachable"})
			return
		}
		defer resp.Body.Close()
		respBody, _ := io.ReadAll(resp.Body)
		c.Data(resp.StatusCode, "application/json", respBody)
	})

	r.GET("/healthz", func(c *gin.Context) {
		c.JSON(http.StatusOK, gin.H{"status": "ok"})
	})

	port := os.Getenv("PORT")
	if port == "" {
		port = "8080"
	}
	r.Run(":" + port)
}
