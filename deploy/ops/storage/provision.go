package main

import (
	"context"
	"fmt"
	"os"
	"strings"
	"time"

	"github.com/minio/madmin-go/v3"
)

const policyName = "mma-objects"
const policy = `{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Effect": "Allow",
      "Action": ["s3:CreateBucket", "s3:GetBucketLocation", "s3:ListBucket", "s3:ListBucketMultipartUploads"],
      "Resource": ["arn:aws:s3:::mma-reports"]
    },
    {
      "Effect": "Allow",
      "Action": ["s3:GetObject", "s3:PutObject", "s3:DeleteObject", "s3:AbortMultipartUpload", "s3:ListMultipartUploadParts"],
      "Resource": ["arn:aws:s3:::mma-reports/*"]
    }
  ]
}`

func secret(name string) string {
	value, err := os.ReadFile("/run/secrets/" + name)
	if err != nil || len(value) == 0 {
		fmt.Fprintln(os.Stderr, "Storage credential unavailable")
		os.Exit(1)
	}
	return strings.TrimSpace(string(value))
}

func ensure(ctx context.Context, client *madmin.AdminClient, name string) bool {
	if err := client.AddCannedPolicy(ctx, policyName, []byte(policy)); err != nil {
		return false
	}
	user, err := client.GetUserInfo(ctx, name)
	if err != nil {
		if err = client.AddUser(ctx, name, secret("s3_secret")); err != nil {
			return false
		}
	} else if user.PolicyName == policyName {
		return true
	}
	_, err = client.AttachPolicy(ctx, madmin.PolicyAssociationReq{User: name, Policies: []string{policyName}})
	return err == nil
}

func main() {
	client, err := madmin.New("minio:9000", secret("s3_admin"), secret("s3_admin_key"), false)
	if err != nil {
		os.Exit(1)
	}
	ctx, cancel := context.WithTimeout(context.Background(), 90*time.Second)
	defer cancel()
	for ctx.Err() == nil {
		if ensure(ctx, client, secret("s3_access")) {
			return
		}
		time.Sleep(2 * time.Second)
	}
	fmt.Fprintln(os.Stderr, "Storage account provisioning failed")
	os.Exit(1)
}
